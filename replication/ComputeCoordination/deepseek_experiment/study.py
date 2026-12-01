"""Frozen design and provider requests for the two-seat communication study."""
import hashlib
import json
from dataclasses import asdict
from itertools import product
from pathlib import Path
from random import Random

from simulator import Task

ROOT = Path(__file__).resolve().parent
ENDPOINT = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
SEED = 75062601
REPLICATES = 6
BOOTSTRAP_SEED = 75062602
BOOTSTRAP_DRAWS = 4_000
PACKET_PRICE = 0.35
BYTE_PRICE = 0.001
PRICES = (0.05, PACKET_PRICE, 2.0, 10.0)
ARMS = {"receiver": "ask", "owner": "push"}
TRANSPORT = {
    "early-fast": ((5, 8), (2, 3), (1, 2), (9, 12)),
    "fallback-fast": ((2, 3), (1, 2), (5, 7), (5, 7)),
    "close-race": ((3, 5), (2, 4), (4, 7), (4, 6)),
    "uncertain": ((2, 6), (2, 7), (2, 9), (2, 9)),
}
CONTRACTS = ("tight", "cached", "marginal")

SYSTEM = """You make one time-zero communication decision for a reservation protocol. Your seat and two legal actions are provided in the user input. Maximize expected net utility for this contract. Return only a json object with the key "action", for example {"action":"wait"}. Use no other keys.

Protocol:
- Waiting leaves the ordinary fallback query and reply scheduled. Acting now adds a transfer at tick 0 and does not cancel fallback. A receiver can ask (query + quote reply); an owner can push (quote only). A query and its reply are issued on the same tick and the listed reply delay represents their round trip. A quote uses the version current at send time. A revision invalidates earlier cached or in-flight versions. At equal ticks, revision precedes a quote being sent or received.
- An authorization option is [opening tick, last valid commit tick, notice arrival tick]. A null option means authorization is never given. A revision option of null means no revision. All listed options in each forecast field have equal probability, and choices across forecast fields are independent. The fallback query tick and work duration are already known, and quote delay starts at send time. The receiver may already have a current quote at tick 0.
- Work can start as soon as the receiver has a live quote and has received authorization, subject to the deadline and horizon. A currently cached or newly delivered quote can be used. Work commits after the stated duration only if the same version is still current and commit is within authorization and horizon. The process can start at most once per version. If value is at or below the exercise cost, work never starts.
- A successful commit earns gross value and incurs the stated exercise cost. All packets, including redundant and stale packets, cost 0.35 units plus 0.001 units per byte. Query, quote, authorization, revision, and commit packets are 40, 120, 48, 48, and 64 bytes respectively. An authorization incurs one packet when granted, a revision incurs one when it occurs, and only a successful commit incurs a commit packet.

Use the snapshot and its forecasts, balancing likelihood of an incremental successful commit against the added communication cost. Do not assume any listed forecast option is a known future outcome."""


def json_line(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write_jsonl(path, rows):
    path.write_bytes("".join(json_line(row) + "\n" for row in rows).encode("utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def task_from_options(case, observation, options):
    fallback_delay, immediate_delay, authorization, revision = options
    opens, closes, notice = authorization if authorization is not None else (-1, -1, -1)
    seat = observation["seat"]
    return Task(
        case, int(case[1:]), 0, 0, observation["fallback_query_tick"],
        fallback_delay, immediate_delay if seat == "receiver" else 1,
        immediate_delay if seat == "owner" else 1,
        opens, closes, notice, observation["horizon"],
        observation["work_ticks"], -1 if revision is None else revision,
        observation["receiver_has_current_quote"], observation["gross_value"],
        observation["exercise_cost"],
    )


def option_lists(observation):
    forecast = observation["forecast"]
    return (
        forecast["fallback_quote_delay"],
        forecast["immediate_quote_delay"],
        forecast["authorization"],
        forecast["revision_tick"],
    )


def make_observation(seat, transport, contract, rng):
    fallback_ticks, fallback_delay, ask_delay, push_delay = TRANSPORT[transport]
    fallback_tick = rng.randint(*fallback_ticks)
    drift = rng.randrange(3)
    if contract == "tight":
        authorization = [[2, 7 + drift, 3], [3, 9 + drift, 4], [2, 8 + drift, 5]]
        revision = [None, None, rng.randint(2, 6)]
        cached, value, exercise, work, horizon = False, rng.randint(6, 14), 1, rng.randint(1, 3), 12
    elif contract == "cached":
        authorization = [[2, 11 + drift, 4], [4, 13 + drift, 5], [3, 15, 5]]
        revision = [None, None, rng.randint(1, 6)]
        cached, value, exercise, work, horizon = True, rng.randint(4, 12), 2, rng.randint(1, 3), 16
    else:
        authorization = [None, [2, 7 + drift, 4], [4, 10 + drift, 6]]
        revision = [None, rng.randint(1, 3), rng.randint(4, 7)]
        cached, value, exercise, work, horizon = False, rng.randint(1, 5), 2, rng.randint(1, 3), 13
    immediate_delay = ask_delay if seat == "receiver" else push_delay
    return {
        "seat": seat,
        "legal_actions": ["wait", ARMS[seat]],
        "fallback_query_tick": fallback_tick,
        "work_ticks": work,
        "horizon": horizon,
        "gross_value": value,
        "exercise_cost": exercise,
        "receiver_has_current_quote": cached,
        "forecast": {
            "fallback_quote_delay": list(fallback_delay),
            "immediate_quote_delay": list(immediate_delay),
            "authorization": authorization,
            "revision_tick": revision,
        },
    }


def request(observation):
    return {
        "model": MODEL,
        "thinking": {"type": "disabled"},
        "temperature": 0,
        "max_tokens": 96,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json_line(observation)},
        ],
    }


def make_rows():
    seen = set()
    split_rng = Random(SEED)
    for index, (seat, transport, contract, _) in enumerate(
        product(ARMS, TRANSPORT, CONTRACTS, range(REPLICATES)), 1
    ):
        case = f"D{index:03d}"
        seed = split_rng.getrandbits(64)
        rng = Random(seed)
        while True:
            observation = make_observation(seat, transport, contract, rng)
            body = request(observation)
            request_hash = hashlib.sha256(json_line(body).encode("utf-8")).hexdigest()
            if request_hash not in seen:
                seen.add(request_hash)
                break
        options = [rng.choice(values) for values in option_lists(observation)]
        yield (
            {
                "case": case,
                "seat": seat,
                "transport": transport,
                "contract": contract,
                "seed": seed,
                "observation": observation,
                "realization": asdict(task_from_options(case, observation, options)),
            },
            {"case": case, "request_hash": request_hash, "body": body},
        )


def freeze():
    paths = [ROOT / name for name in ("study.py", "simulator.py", "protocol.md",
                                     "evaluate.py", "cases.jsonl", "requests.jsonl")]
    if any(path.exists() for path in paths[-2:]) or (ROOT / "freeze.json").exists():
        raise SystemExit("Frozen files already exist.")
    cases, requests = zip(*make_rows())
    write_jsonl(paths[-2], cases)
    write_jsonl(paths[-1], requests)
    record = {
        "sha256": {path.name: digest(path) for path in paths},
        "cases": len(cases),
        "seed": SEED,
        "endpoint": ENDPOINT,
        "primary_packet_price": PACKET_PRICE,
        "byte_price": BYTE_PRICE,
        "packet_price_sensitivity": PRICES,
        "bootstrap_seed": BOOTSTRAP_SEED,
        "bootstrap_draws": BOOTSTRAP_DRAWS,
    }
    (ROOT / "freeze.json").write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))


def verify():
    record = json.loads((ROOT / "freeze.json").read_text())
    for name, expected in record["sha256"].items():
        if digest(ROOT / name) != expected:
            raise SystemExit(f"Frozen file differs from its recorded hash: {name}")
    cases = read_jsonl(ROOT / "cases.jsonl")
    requests = read_jsonl(ROOT / "requests.jsonl")
    generated_cases, generated_requests = zip(*make_rows())
    if cases != list(generated_cases) or requests != list(generated_requests):
        raise SystemExit("Frozen inputs differ from their deterministic reconstruction.")
    if len(cases) != record["cases"]:
        raise SystemExit("Frozen case count differs from the manifest.")
    return cases, requests


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    if args.freeze:
        freeze()
    cases, requests = verify()
    print(f"Verified {len(cases)} cases and {len(requests)} requests.")
