"""Construct and verify a frozen matched marginal-versus-joint forecast experiment."""
import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import sys

ROOT = Path(__file__).resolve().parent
LEGACY = ROOT.parents[1] / "deepseek_experiment"
sys.path.insert(0, str(LEGACY))
from evaluate import execute_action, utility
from simulator import Task
from study import ARMS, BYTE_PRICE, ENDPOINT, MODEL, PACKET_PRICE, digest, json_line, read_jsonl, write_jsonl

SEED = 75062631
BOOTSTRAP_SEED = 75062632
BOOTSTRAP_DRAWS = 4000
COUNTS = {"switch": 20, "wait_control": 4, "early_control": 4}
MODES = ("marginal", "reference", "joint_a", "joint_b")
CELL_ORDER = tuple(product(range(2), repeat=2))
SYSTEM = """Make one communication decision at tick 0, maximizing expected net utility. Return only a JSON object such as {"action":"wait"}, using one of the stated legal actions.

Waiting leaves a routine fallback query scheduled. Issuing ask adds a query and reply now, and issuing push adds a quote now. The fallback still runs. The known fallback_arrival is when its reply arrives. immediate_delay is when a quote sent now would arrive. Queries and replies are issued on the same tick and quote delay includes transport. There are no version revisions in these cases.

Each authorization entry in the input is [open tick, last permissible commit tick, notice arrival tick]. Work starts when a current quote and authorization notice are both present. The receiver may already have a current quote at tick 0. Work may commit after the stated work duration if it finishes by the authorization deadline and horizon, and only if gross value exceeds exercise cost. A commit earns gross value minus exercise cost and adds a commit packet. Each sent packet costs 0.35 units plus 0.001 units per byte. Query, quote, authorization, and commit packets are 40, 120, 48, and 64 bytes. The fixed fallback query, reply and authorization packets occur in either action.

Each marginal field lists equally likely possibilities. If only marginal evidence is available, average over all their equally likely combinations. A table row gives immediate_delay, authorization, and a count out of the sum of counts. The counts encode probabilities, not realized future events. A calibrated paired forecast represents the joint distribution under historical calibration. A product-reference table was constructed by crossing the marginal fields and supplies no measured evidence of dependence. Use a supplied calibrated paired table when available. Compare whether the possible extra commits justify extra packets."""


def make_snapshot(seat, profile, rng):
    work = rng.randint(1, 3)
    fast = rng.randint(1, 3)
    notice = rng.randint(2, 4)
    opening = rng.randint(1, notice)
    deadline = max(fast, notice) + work + rng.randint(0, 1)
    slow = deadline + rng.randint(1, 3)
    fallback_arrival = deadline + rng.randint(1, 3)
    slack = max(slow, fallback_arrival) + work + rng.randint(1, 3)
    if profile == "early_control":
        slow = fast + 1
        deadline = max(slow, notice) + work + 1
        slack = deadline + rng.randint(1, 3)
        fallback_arrival = slack + rng.randint(1, 3)
    slack_notice = rng.randint(2, 5)
    slack_opening = rng.randint(1, slack_notice)
    cross = rng.choice((6, 7))
    net = rng.randint(3, 6 if cross == 6 else 8) if seat == "receiver" else rng.randint(2, 4)
    exercise = rng.randint(1, 4)
    fallback_tick = rng.randint(1, fallback_arrival - 1)
    actions = ["wait", ARMS[seat]]
    rng.shuffle(actions)
    return {
        "seat": seat, "legal_actions": actions, "fallback_arrival": fallback_arrival,
        "fallback_query_tick": fallback_tick, "work_ticks": work,
        "horizon": max(slack, slack_notice + work) + rng.randint(0, 3),
        "gross_value": net + exercise, "exercise_cost": exercise,
        "receiver_has_current_quote": profile == "wait_control",
    }, (fast, slow), ((opening, deadline, notice), (slack_opening, slack, slack_notice)), cross


def task(snapshot, delay, auth):
    opens, closes, notice = auth
    tick = snapshot["fallback_query_tick"]
    receiver = snapshot["seat"] == "receiver"
    return Task(
        "latent", -1, 0, 0, tick, snapshot["fallback_arrival"] - tick,
        delay if receiver else 1, 1 if receiver else delay, opens, closes, notice,
        snapshot["horizon"], snapshot["work_ticks"], -1, snapshot["receiver_has_current_quote"],
        snapshot["gross_value"], snapshot["exercise_cost"],
    )


def outcomes(snapshot, delays, auth):
    early = ARMS[snapshot["seat"]]
    return [
        {action: utility(execute_action(task(snapshot, delays[i], auth[j]), action), PACKET_PRICE)
         for action in ("wait", early)}
        for i, j in CELL_ORDER
    ]


def expected(cells, counts):
    n = sum(counts)
    return {
        action: sum(weight * cell[action] for weight, cell in zip(counts, cells)) / n
        for action in cells[0]
    }


def optimal(scores):
    return max(scores, key=scores.get)


def body(observation):
    return {
        "model": MODEL, "thinking": {"type": "disabled"}, "temperature": 0, "max_tokens": 96,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json_line(observation)},
        ],
    }


def render(snapshot, delays, auth, row_order, forecast_counts):
    observation = {
        **snapshot,
        "marginal_immediate_delay": [delays[i] for i in row_order[:2]],
        "marginal_authorization": [auth[i] for i in row_order[2:4]],
    }
    if forecast_counts is not None:
        kind, counts = forecast_counts
        observation["forecast_table"] = {
            "type": kind, "columns": ["immediate_delay", "authorization", "count"],
            "rows": [[delays[i], auth[j], counts[2*i+j]] for i, j in row_order[4:]],
        }
    return body(observation)


def make_rows():
    rng = Random(SEED)
    used = set()
    count = 0
    for seat in ARMS:
        for profile, n in COUNTS.items():
            for replicate in range(n):
                count += 1
                case = f"I{count:03d}"
                seed = rng.getrandbits(64)
                independent = Random(seed)
                while True:
                    snapshot, delays, auth, cross = make_snapshot(seat, profile, independent)
                    reference = [4] * 4
                    aligned = [cross, 8 - cross, 8 - cross, cross]
                    opposed = [8 - cross, cross, cross, 8 - cross]
                    a, b = (aligned, opposed) if replicate % 2 == 0 else (opposed, aligned)
                    cells = outcomes(snapshot, delays, auth)
                    moves = [optimal(expected(cells, coupling)) for coupling in (a, b)]
                    valid = {
                        "switch": moves[0] != moves[1],
                        "wait_control": moves == ["wait", "wait"],
                        "early_control": moves == [ARMS[seat], ARMS[seat]],
                    }
                    if not valid[profile]:
                        continue
                    i, j, cells_ordered = [0, 1], [0, 1], list(CELL_ORDER)
                    independent.shuffle(i)
                    independent.shuffle(j)
                    independent.shuffle(cells_ordered)
                    order = [*i, *j, *cells_ordered]
                    forecasts = (None, ("product reference", reference),
                                 ("calibrated paired forecast", a), ("calibrated paired forecast", b))
                    requests = []
                    for mode, forecast in zip(MODES, forecasts):
                        request_body = render(snapshot, delays, auth, order, forecast)
                        key = sha256(json_line(request_body).encode("utf-8")).hexdigest()
                        requests.append({"case": f"{case}-{mode}", "request_hash": key, "body": request_body})
                    keys = {request["request_hash"] for request in requests}
                    if keys & used or len(keys) != len(MODES):
                        continue
                    used.update(keys)
                    break
                rotate = replicate % len(MODES)
                requests = requests[rotate:] + requests[:rotate]
                yield {
                    "case": case, "seat": seat, "profile": profile, "seed": seed, "snapshot": snapshot,
                    "delays": delays, "authorization": auth,
                    "probability_counts": {"joint_a": a, "joint_b": b, "reference": reference},
                }, requests


LOCK_FILES = (
    "design.py", "capture.py", "score.py", "protocol.md", "cases.jsonl", "requests.jsonl",
    "../../deepseek_experiment/simulator.py", "../../deepseek_experiment/collect.py",
    "../../deepseek_experiment/evaluate.py", "../../deepseek_experiment/study.py",
)


def generated():
    rows = list(make_rows())
    cases = [case for case, _ in rows]
    requests = [request for _, batch in rows for request in batch]
    return cases, requests


def freeze():
    if any((ROOT / name).exists() for name in ("lock.json", "cases.jsonl", "requests.jsonl")):
        raise SystemExit("The protocol is already frozen.")
    cases, requests = generated()
    write_jsonl(ROOT / "cases.jsonl", cases)
    write_jsonl(ROOT / "requests.jsonl", requests)
    lock = {
        "files_sha256": {name: digest(ROOT / name) for name in LOCK_FILES},
        "templates": len(cases), "requests": len(requests), "endpoint": ENDPOINT,
        "seed": SEED, "bootstrap_seed": BOOTSTRAP_SEED, "bootstrap_draws": BOOTSTRAP_DRAWS,
        "packet_price": PACKET_PRICE, "byte_price": BYTE_PRICE,
    }
    (ROOT / "lock.json").write_bytes((json.dumps(lock, indent=2) + "\n").encode("utf-8"))


def verify():
    lock = json.loads((ROOT / "lock.json").read_text())
    for name, recorded in lock["files_sha256"].items():
        if digest(ROOT / name) != recorded:
            raise SystemExit(f"Frozen file differs: {name}")
    cases = read_jsonl(ROOT / "cases.jsonl")
    requests = read_jsonl(ROOT / "requests.jsonl")
    if [cases, requests] != json.loads(json_line(generated())):
        raise SystemExit("Regenerated inputs differ from frozen inputs.")
    if len(cases) != lock["templates"] or len(requests) != lock["requests"]:
        raise SystemExit("Template or request count differs from the lock.")
    return cases, requests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    if parser.parse_args().freeze:
        freeze()
    cases, requests = verify()
    print(f"Verified {len(cases)} templates and {len(requests)} exact requests.")
