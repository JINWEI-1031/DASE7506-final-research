"""Freeze, collect, or score the paired packet-price transfer study."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import os
from pathlib import Path
from random import Random
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
from design import (
    ARMS, CELL_ORDER, ENDPOINT, MODEL, body, digest, execute_action, expected, json_line,
    make_snapshot, optimal, read_jsonl, render, task, utility, write_jsonl,
)
from collect import CaptureError, acquire
from evaluate import quantile, validate_capture

SEED = 75062651
BOOTSTRAP_SEED = 75062652
PRICES = (0.10, 0.55, 1.40)
PATTERNS = {
    "low_cross": (True, False, False), "high_cross": (True, True, False),
    "always_early": (True, True, True), "always_wait": (False, False, False),
}
MIN_MARGIN = 0.08
FILES = ("tariff.py", "README.md", "cases.jsonl", "requests.jsonl", "../design.py",
         "../../../deepseek_experiment/simulator.py", "../../../deepseek_experiment/collect.py",
         "../../../deepseek_experiment/evaluate.py", "../../../deepseek_experiment/study.py")


def scores_at(case, price):
    snap = case["snapshot"]
    early = ARMS[case["seat"]]
    cells = [
        {action: utility(execute_action(task(snap, case["delays"][i], case["authorization"][j]), action), price)
         for action in ("wait", early)}
        for i, j in CELL_ORDER
    ]
    return expected(cells, case["counts"])


def generated():
    cases, requests, seen = [], [], set()
    seed_rng = Random(SEED)
    for seat, early in ARMS.items():
        for profile, pattern in PATTERNS.items():
            for replicate in range(3):
                seed = seed_rng.getrandbits(64)
                rng = Random(seed)
                case_id = f"T{len(cases)+1:03d}"
                while True:
                    snapshot, delays, auth, _ = make_snapshot(seat, "switch", rng)
                    snapshot["gross_value"] = snapshot["exercise_cost"] + rng.randint(2, 15)
                    x = rng.randint(1, 7)
                    counts = [x, 8-x, 8-x, x]
                    case = {
                        "case": case_id, "seat": seat, "profile": profile, "seed": seed,
                        "snapshot": snapshot, "delays": delays, "authorization": auth, "counts": counts,
                    }
                    scores = [scores_at(case, price) for price in PRICES]
                    if tuple(optimal(values) == early for values in scores) != pattern:
                        continue
                    if min(abs(values[early] - values["wait"]) for values in scores) < MIN_MARGIN:
                        continue
                    i, j, rows = [0, 1], [0, 1], list(CELL_ORDER)
                    rng.shuffle(i)
                    rng.shuffle(j)
                    rng.shuffle(rows)
                    joint = render(snapshot, delays, auth, [*i, *j, *rows],
                                   ("calibrated paired forecast", counts))
                    observation = json.loads(joint["messages"][1]["content"])
                    batch = []
                    for index, price in enumerate(PRICES):
                        request = body({**observation, "packet_price": price})
                        system = request["messages"][0]["content"]
                        request["messages"][0]["content"] = system.replace(
                            "0.35 units plus 0.001 units per byte",
                            "packet_price units plus 0.001 units per byte",
                        )
                        key = sha256(json_line(request).encode()).hexdigest()
                        batch.append({"case": f"{case_id}-{index}", "request_hash": key, "body": request})
                    keys = {request["request_hash"] for request in batch}
                    if keys & seen or len(keys) != len(PRICES):
                        continue
                    seen.update(keys)
                    break
                cases.append(case)
                requests.extend(batch[replicate:] + batch[:replicate])
    return cases, requests


def freeze():
    if any((ROOT / name).exists() for name in ("lock.json", "cases.jsonl", "requests.jsonl")):
        raise SystemExit("Tariff study is already frozen.")
    cases, requests = generated()
    write_jsonl(ROOT / "cases.jsonl", cases)
    write_jsonl(ROOT / "requests.jsonl", requests)
    lock = {
        "sha256": {name: digest(ROOT / name) for name in FILES},
        "templates": len(cases), "requests": len(requests), "prices": PRICES,
        "endpoint": ENDPOINT, "model": MODEL, "seed": SEED, "bootstrap_seed": BOOTSTRAP_SEED,
    }
    (ROOT / "lock.json").write_bytes((json.dumps(lock, indent=2) + "\n").encode())


def verify():
    lock = json.loads((ROOT / "lock.json").read_text())
    for name, checksum in lock["sha256"].items():
        if digest(ROOT / name) != checksum:
            raise SystemExit(f"Frozen path differs: {name}")
    cases, requests = [read_jsonl(ROOT / name) for name in ("cases.jsonl", "requests.jsonl")]
    if [cases, requests] != json.loads(json_line(generated())):
        raise SystemExit("Tariff cases or requests differ from the regenerated rows.")
    lookup = {request["case"]: request for request in requests}
    for case in cases:
        bodies = [lookup[f"{case['case']}-{i}"]["body"] for i in range(len(PRICES))]
        adjusted = []
        for price, request in zip(PRICES, bodies):
            observation = json.loads(request["messages"][1]["content"])
            if observation.pop("packet_price") != price:
                raise SystemExit("Tariff differs from its frozen value.")
            adjusted.append([request["messages"][0]["content"], observation])
        if adjusted[1:] != [adjusted[0]] * (len(PRICES) - 1):
            raise SystemExit("Within-template fields vary beyond price.")
    if len(cases) != lock["templates"] or len(requests) != lock["requests"]:
        raise SystemExit("Frozen count differs from manifest.")
    return cases, requests


def capture(requests, cache):
    pending = []
    for request in requests:
        if (cache / f"{request['request_hash']}.json").exists():
            validate_capture(cache, request)
        else:
            pending.append(request)
    print(f"Frozen requests: {len(requests)}. To capture: {len(pending)}.", flush=True)
    if not pending:
        return 0
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        print("Set DEEPSEEK_API_KEY for uncached requests.", file=sys.stderr)
        return 2
    cache.mkdir(parents=True, exist_ok=True)
    try:
        acquire(cache, pending[0], key)
    except CaptureError as exc:
        print(f"{pending[0]['case']}: {exc}", file=sys.stderr)
        return 1
    failures = 0
    with ThreadPoolExecutor(max_workers=6) as executor:
        jobs = {executor.submit(acquire, cache, req, key): req for req in pending[1:]}
        for index, job in enumerate(as_completed(jobs), 2):
            try:
                job.result()
            except CaptureError as exc:
                failures += 1
                print(f"{jobs[job]['case']}: {exc}", file=sys.stderr, flush=True)
                if str(exc) in {"HTTP 401", "HTTP 402", "HTTP 403"}:
                    for future in jobs:
                        future.cancel()
                    return 1
            if index % 12 == 0 or index == len(pending):
                print(f"Processed {index}/{len(pending)}, {failures} failures.", flush=True)
    return int(bool(failures))


def score_template(case, records):
    lookup = [scores_at(case, price) for price in PRICES]
    early = ARMS[case["seat"]]
    choices = {
        "deepseek": [record["action"] for record in records],
        "exact": [optimal(values) for values in lookup],
        "fast_tight_cue": ([early] if case["counts"][0] > 4 else ["wait"]) * len(PRICES),
        "best_constant": [optimal({action: mean(values[action] for values in lookup)
                                   for action in ("wait", early)})] * len(PRICES),
        "always_wait": ["wait"] * len(PRICES),
        "always_early": [early] * len(PRICES),
    }
    scores = {name: [values[action] for values, action in zip(lookup, actions)]
              for name, actions in choices.items()}
    return {
        "case": case["case"], "seat": case["seat"], "profile": case["profile"], "choices": choices,
        "scores": scores,
        "early_rate_increases_with_price": any(
            left == "wait" and right == early
            for left, right in zip(choices["deepseek"], choices["deepseek"][1:])
        ),
    }


def group(rows):
    n = len(rows)
    strata = defaultdict(list)
    for index, row in enumerate(rows):
        strata[(row["seat"], row["profile"])].append(index)
    rng = Random(BOOTSTRAP_SEED)
    samples = [[rng.choice(indices) for indices in strata.values() for _ in indices] for _ in range(4_000)]
    policy_summary = {}
    for policy in rows[0]["scores"]:
        deltas = [mean(row["scores"]["deepseek"]) - mean(row["scores"][policy]) for row in rows]
        boot = sorted(sum(deltas[index] for index in sample) / n for sample in samples)
        policy_summary[policy] = {
            "mean_expected_utility": mean(mean(row["scores"][policy]) for row in rows),
            "mean_regret_vs_exact": mean(mean(row["scores"]["exact"]) - mean(row["scores"][policy]) for row in rows),
            "correct_price_actions": sum(sum(a == b for a, b in zip(row["choices"][policy], row["choices"]["exact"]))
                                         for row in rows),
            "all_three_correct": sum(row["choices"][policy] == row["choices"]["exact"] for row in rows),
            "action_changes_across_price": sum(len(set(row["choices"][policy])) > 1 for row in rows),
            "paired_deepseek_minus_policy": {
                "mean": mean(deltas), "ci95": [quantile(boot, 0.025), quantile(boot, 0.975)],
            },
        }
    return {
        "templates": n, "policies": policy_summary,
        "wrong_direction_changes": sum(row["early_rate_increases_with_price"] for row in rows),
    }


def score(cases, requests, cache, output):
    records = {req["case"]: validate_capture(cache, req) for req in requests}
    if len({record["id"] for record in records.values()}) != len(requests):
        raise SystemExit("Nonunique response IDs in tariff capture.")
    rows = [score_template(case, [records[f"{case['case']}-{i}"] for i in range(len(PRICES))]) for case in cases]
    groups = {
        "pooled": group(rows),
        "crossovers": group([row for row in rows if row["profile"].endswith("cross")]),
        "controls": group([row for row in rows if row["profile"].startswith("always")]),
    }
    for name in (*PATTERNS, *ARMS):
        groups[name] = group([row for row in rows if name in (row["profile"], row["seat"])])
    usage = Counter()
    for record in records.values():
        usage.update({name: value for name, value in record["usage"].items() if type(value) is int})
    summary = {
        "prices": PRICES, "requests": len(requests), "usage": dict(usage),
        "attempt_counts": dict(Counter(row["attempts"] for row in records.values())),
        "models": dict(Counter(row["returned_model"] for row in records.values())),
        "groups": groups,
    }
    output.mkdir(parents=True, exist_ok=True)
    write_jsonl(output / "templates.jsonl", rows)
    (output / "summary.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode())
    print(f"Evaluated {len(rows)} tariff templates and {len(records)} responses.")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "verify", "capture", "score"))
    parser.add_argument("--cache", type=Path, default=ROOT / "raw")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    if args.command == "freeze":
        freeze()
    cases, requests = verify()
    if args.command == "capture":
        raise SystemExit(capture(requests, args.cache))
    if args.command == "score":
        raise SystemExit(score(cases, requests, args.cache, args.output))
    print(f"Verified {len(cases)} tariff templates and {len(requests)} exact requests.")
