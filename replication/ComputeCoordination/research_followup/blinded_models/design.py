"""Generate and verify the prospective forecast-content panel."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
from pathlib import Path
from random import Random
import sys

ROOT = Path(__file__).resolve().parent
SEED = 7506120108
STUDY = ROOT.parents[1] / "depth_study" / "model_information"
PROVIDERS = {
    "deepseek": {"model": "deepseek-flash", "env": ("DEEPSEEK_API_KEY",),
                 "endpoint": "https://api.deepseek.com/chat/completions",
                 "thinking": {"thinking": {"type": "disabled"}}},
    "qwen": {"model": "qwen3.8-flash", "env": ("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
             "endpoint": "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions",
             "thinking": {"enable_thinking": False}},
}
ACTIONS = {"receiver": "ask", "owner": "push"}
CELLS = list(product(range(2), range(3)))
SYSTEM = """Choose the tick-0 legal communication action with the highest expected net utility. Return exactly one JSON object containing the key action, with one legal action as its value.

The fallback query and quote already scheduled run under either choice. No current quote is cached at tick 0 and no revision occurs. Waiting sends no extra immediate packets. Asking sends an extra query and quote at tick 0. Pushing sends an extra quote at tick 0. The immediate arrival tick is when the extra quote would arrive, and fallback arrival is known.

An authorization is [open tick, last valid commit tick, notice arrival tick]. Work starts after the receiver has a quote and the notice and the window has opened. It finishes after the stated work duration. A commit occurs if work finishes by both the deadline and horizon, and gross value exceeds exercise cost. One commit earns gross value minus exercise cost and sends a commit packet. Work that does not commit earns nothing and sends no commit packet. A query, quote, and commit use 40, 120, and 64 bytes, respectively. Every packet also incurs the listed fixed packet price, plus the listed price per byte. The fixed scheduled fallback and authorization packet costs are the same under either choice.

Each forecast row gives the immediate arrival tick, authorization, and frequency count. The joint probability is that row's count divided by the sum of all counts. The rows describe exclusive possible futures. Choose now before the row is realized."""


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def digest(data):
    return sha256(data).hexdigest()


def read_rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def write_rows(path, rows):
    path.write_bytes(b"".join(encode(row) + b"\n" for row in rows))


def make_panel():
    rng = Random(SEED)
    cases, requests = [], []
    for index in range(12):
        name = f"B{index + 1:02d}"
        kind = "notice" if index < 8 else "tariff"
        seat = tuple(ACTIONS)[index % 2]
        early = ACTIONS[seat]
        fast, work = rng.randint(1, 4), rng.randint(2, 4)
        early_notice = rng.randint(1, 4)
        short = max(fast, early_notice) + work + rng.randint(0, 1)
        long = short + 1
        late_notice = short
        slow, fallback = long + rng.randint(1, 4), long + rng.randint(1, 4)
        other = max(slow, fallback) + work + rng.randint(1, 3)
        openings = (rng.randint(0, early_notice), rng.randint(0, early_notice), 0)
        horizon = other + rng.randint(0, 3)
        quote_bytes, packet_count = (160, 2) if seat == "receiver" else (120, 1)
        net, exercise = rng.randint(4, 8), rng.randint(1, 5)
        mid_price = rng.randint(3, 5) * 100 if seat == "receiver" else rng.randint(6, 8) * 100
        high_count = rng.choice((6, 7))
        high_price = (high_count * (net * 1000 - 64) + 20 * (quote_bytes + 400)) // (20 * packet_count + high_count) + 1
        potential = encode([seat, fast, slow, fallback, [short, long, other], openings, early_notice, horizon, work, net, exercise])
        assert potential not in {case["contract_signature"].encode() for case in cases}
        row_order = rng.sample(CELLS, len(CELLS))
        moves = rng.sample(["wait", early], 2)
        conditions = []
        for mapping, orientation in product(range(2), repeat=2):
            if kind == "notice":
                rescue = mapping
                packet_price = mid_price
            else:
                rescue = (index - 8) // 2
                packet_price = (mid_price, high_price)[mapping]
            notices = [late_notice, late_notice, 0]
            notices[rescue] = early_notice
            auth = list(zip(openings, (short, long, other), notices))
            first = high_count if orientation == 0 else 8 - high_count
            counts = ((first, 8 - first, 2), (8 - first, first, 2))
            delays = (fast, slow)
            snapshot = {
                "seat": seat, "legal_actions": moves, "fallback_arrival": fallback,
                "fallback_query_tick": min(fast, fallback - 1), "horizon": horizon,
                "work_ticks": work, "gross_value": net + exercise, "exercise_cost": exercise,
                "packet_price": packet_price / 1000, "byte_price": 0.001,
                "forecast": {"columns": ["immediate_arrival", "authorization", "count"],
                             "rows": [[delays[i], auth[j], counts[i][j]] for i, j in row_order]},
            }
            rescue_count = counts[0][rescue]
            delta_20mills = rescue_count * (net * 1000 - packet_price - 64) - 20 * (packet_count * packet_price + quote_bytes)
            assert abs(delta_20mills) >= 1000
            oracle = early if delta_20mills > 0 else "wait"
            assert (oracle == early) == (orientation == rescue and (kind == "notice" or mapping == 0))
            arm = f"{mapping}{orientation}"
            conditions.append({"arm": arm, "mapping_or_tariff": mapping, "orientation": orientation,
                               "rescue_window": rescue, "rescue_count": rescue_count, "oracle": oracle,
                               "delta_20mills": delta_20mills, "snapshot": snapshot})
        cases.append({"contract": name, "stratum": kind, "contract_signature": potential.decode(),
                      "conditions": conditions})
        for condition in conditions:
            for provider, settings in PROVIDERS.items():
                body = {"model": settings["model"], **settings["thinking"], "temperature": 0, "max_tokens": 96,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "system", "content": SYSTEM},
                                     {"role": "user", "content": encode(condition["snapshot"]).decode()}]}
                requests.append({"contract": name, "arm": condition["arm"], "provider": provider,
                                 "request_sha256": digest(encode(body)), "body": body})
    rng.shuffle(requests)
    return json.loads(encode(cases)), requests


def validate_oracle(cases, requests):
    sys.path.insert(0, str(STUDY.parents[1] / "deepseek_experiment"))
    from evaluate import execute_action, utility
    spec = spec_from_file_location("archived_design", STUDY / "design.py")
    original = module_from_spec(spec)
    spec.loader.exec_module(original)

    assert len(cases) == 12 and len(requests) == 96
    assert len({request["request_sha256"] for request in requests}) == 96
    prompts = {}
    for request in requests:
        assert request["request_sha256"] == digest(encode(request["body"]))
        pair = request["contract"], request["arm"]
        messages = request["body"]["messages"]
        assert prompts.setdefault(pair, messages) == messages
    min_gap = float("inf")
    grouped = Counter()
    for case in cases:
        grouped[case["stratum"]] += 1
        for condition in case["conditions"]:
            snapshot = condition["snapshot"]
            assert json.loads(prompts[case["contract"], condition["arm"]][1]["content"]) == snapshot
            table = snapshot["forecast"]["rows"]
            delay_counts, window_counts = Counter(), Counter()
            expected = Counter()
            for delay, authorization, count in table:
                delay_counts[delay] += count
                window_counts[tuple(authorization)] += count
                for action in snapshot["legal_actions"]:
                    action_task = original.task(dict(snapshot, receiver_has_current_quote=False), delay, authorization)
                    expected[action] += count * utility(execute_action(action_task, action), snapshot["packet_price"])
            assert sorted(delay_counts.values()) == [10, 10]
            assert sorted(window_counts.values()) == [4, 8, 8]
            early = ACTIONS[snapshot["seat"]]
            difference = (expected[early] - expected["wait"]) / 20
            assert abs(condition["delta_20mills"] / 20000 - difference) < 1e-10
            assert max(expected, key=expected.get) == condition["oracle"]
            min_gap = min(min_gap, abs(difference))
    assert grouped == {"notice": 8, "tariff": 4}
    return {"contracts": dict(grouped), "model_request_count": len(requests), "minimum_oracle_margin": min_gap}


FILES = ("design.py", "run.py", "protocol.md", "cases.jsonl", "requests.jsonl",
         "../../depth_study/model_information/design.py", "../../deepseek_experiment/evaluate.py",
         "../../deepseek_experiment/simulator.py", "../../deepseek_experiment/study.py")


def verify():
    lock = json.loads((ROOT / "lock.json").read_bytes())
    for path, expected in lock["sha256"].items():
        if digest((ROOT / path).read_bytes()) != expected:
            raise SystemExit(f"Freeze mismatch in {path}")
    cases, requests = read_rows(ROOT / "cases.jsonl"), read_rows(ROOT / "requests.jsonl")
    assert (cases, requests) == make_panel()
    return cases, requests, validate_oracle(cases, requests)


def freeze():
    if (ROOT / "lock.json").exists():
        raise SystemExit("Freeze already exists")
    cases, requests = make_panel()
    print(validate_oracle(cases, requests))
    write_rows(ROOT / "cases.jsonl", cases)
    write_rows(ROOT / "requests.jsonl", requests)
    lock = {"seed": SEED, "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
            "sha256": {path: digest((ROOT / path).read_bytes()) for path in FILES}}
    (ROOT / "lock.json").write_bytes(encode(lock) + b"\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["--freeze"]:
        freeze()
    elif not sys.argv[1:]:
        print(json.dumps(verify()[2], indent=2))
    else:
        raise SystemExit("Use no arguments to verify, or --freeze once to freeze.")
