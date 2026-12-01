"""Freeze, verify, and optionally collect a matched counterexample bank."""

from collections import Counter
from datetime import datetime, timezone
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
import os
from pathlib import Path
from random import Random
from statistics import mean
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from design import ACTIONS, CELLS, PROVIDERS, STUDY, SYSTEM, digest, encode, read_rows, write_rows
import run
from retry import endpoint

SEED = 7506120173
LOCK = HERE / "stress_lock.json"
RECORDS = HERE / "records.jsonl"
FILES = ("stress.py", "stress_protocol.md", "stress_cases.jsonl", "stress_requests.jsonl",
         "../design.py", "../run.py", "../lock.json")


def make_bank():
    rng = Random(SEED)
    cases, requests = [], []
    for index in range(4):
        label = f"S{index + 1:02d}"
        seat = tuple(ACTIONS)[index % 2]
        action = ACTIONS[seat]
        packets, packet_bytes = (2, 160) if seat == "receiver" else (1, 120)
        fast, early_notice = rng.randint(1, 3), rng.randint(2, 3)
        late_notice = early_notice + 1
        work = rng.randint(3, 5)
        rescue_deadline = max(fast, late_notice) + work
        fallback = rescue_deadline + rng.randint(1, 2)
        slow = rescue_deadline + rng.randint(1, 4)
        mechanism = "fallback_succeeds" if index < 2 else "fast_misses"
        other_deadline = (max(fallback, slow) + work + rng.randint(0, 2)
                          if mechanism == "fallback_succeeds" else max(fast, early_notice) + work - 1)
        neutral_deadline = max(fallback, slow) + work + rng.randint(3, 5)
        openings = (rng.randint(0, early_notice), rng.randint(0, late_notice), 0)
        net, exercise = rng.randint(4, 8), rng.randint(1, 5)
        price = (4 * (net * 1000 - 64) - 20 * packet_bytes) // (20 * packets + 4)
        count_high = rng.choice((6, 7))
        row_order, moves = rng.sample(CELLS, len(CELLS)), rng.sample(["wait", action], 2)
        conditions = []
        for rescue, orientation in product(range(2), repeat=2):
            deadlines = [other_deadline, other_deadline, neutral_deadline]
            deadlines[rescue] = rescue_deadline
            auth = list(zip(openings, deadlines, (early_notice, late_notice, 0)))
            assert all(open_tick <= notice <= deadline for open_tick, deadline, notice in auth)
            first = count_high if orientation == 0 else 8 - count_high
            counts = ((first, 8 - first, 2), (8 - first, first, 2))
            delays = (fast, slow)
            snapshot = {"seat": seat, "legal_actions": moves, "work_ticks": work,
                        "fallback_arrival": fallback, "fallback_query_tick": min(fast, fallback - 1),
                        "horizon": neutral_deadline + 1, "gross_value": net + exercise,
                        "exercise_cost": exercise, "packet_price": price / 1000, "byte_price": .001,
                        "forecast": {"columns": ["immediate_arrival", "authorization", "count"],
                                     "rows": [[delays[i], auth[j], counts[i][j]] for i, j in row_order]}}
            extra_cost = 20 * (packets * price + packet_bytes)
            commit_surplus = net * 1000 - price - 64
            delta = counts[0][rescue] * commit_surplus - extra_cost
            cue_delta = counts[0][0] * commit_surplus - extra_cost
            assert abs(delta) > 1000 and abs(cue_delta) > 1000
            oracle, cue = (action if d > 0 else "wait" for d in (delta, cue_delta))
            condition = {"arm": f"{rescue}{orientation}", "oracle": oracle, "cue": cue,
                         "delta_20mills": delta, "snapshot": snapshot, "rescue_window": rescue}
            conditions.append(condition)
            for provider, settings in PROVIDERS.items():
                body = {"model": settings["model"], **settings["thinking"], "temperature": 0, "max_tokens": 96,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "system", "content": SYSTEM},
                                     {"role": "user", "content": encode(snapshot).decode()}]}
                requests.append({"contract": label, "arm": condition["arm"], "provider": provider,
                                 "request_sha256": digest(encode(body)), "body": body})
        cases.append({"contract": label, "stratum": "notice", "mechanism": mechanism, "conditions": conditions})
    rng.shuffle(requests)
    return json.loads(encode(cases)), requests


def validate(cases, requests):
    sys.path.insert(0, str(STUDY.parents[1] / "deepseek_experiment"))
    from evaluate import execute_action, utility
    spec = spec_from_file_location("archived_stress_design", STUDY / "design.py")
    old = module_from_spec(spec)
    spec.loader.exec_module(old)
    assert len(cases) == 4 and len(requests) == 32
    assert len({request["request_sha256"] for request in requests}) == 32
    minimum = float("inf")
    templates = []
    for case in cases:
        valid, losses = [], []
        for condition in case["conditions"]:
            snapshot = condition["snapshot"]
            delay_counts, window_counts, values = Counter(), Counter(), Counter()
            for delay, window, count in snapshot["forecast"]["rows"]:
                delay_counts[delay] += count
                window_counts[tuple(window)] += count
                for move in snapshot["legal_actions"]:
                    task = old.task(dict(snapshot, receiver_has_current_quote=False), delay, window)
                    values[move] += count * utility(execute_action(task, move), snapshot["packet_price"]) / 20
            assert sorted(delay_counts.values()) == [10, 10]
            assert sorted(window_counts.values()) == [4, 8, 8]
            early = ACTIONS[snapshot["seat"]]
            delta = values[early] - values["wait"]
            assert abs(condition["delta_20mills"] / 20000 - delta) < 1e-10
            assert max(values, key=values.get) == condition["oracle"]
            matches = condition["cue"] == condition["oracle"]
            assert matches == (condition["rescue_window"] == 0)
            valid.append(matches)
            losses.append(0 if matches else abs(delta))
            minimum = min(minimum, abs(delta))
        templates.append({"contract": case["contract"], "mechanism": case["mechanism"],
                          "cue_correct": sum(valid), "oracle_correct": 4,
                          "cue_mean_regret": mean(losses), "cue_wrong_corner_regrets": [round(loss, 10) for loss in losses if loss]})
    return {"templates": templates, "oracle_correct": 16, "cue_correct": sum(t["cue_correct"] for t in templates),
            "oracle_full_templates": 4, "cue_full_templates": 0, "cue_correct_when_earlier_notice_rescues": 8,
            "cue_correct_when_later_notice_rescues": 0, "paired_oracle_accuracy_advantage": 0.5,
            "paired_advantage_observed_template_range": [0.5, 0.5],
            "minimum_oracle_margin": minimum, "mean_cue_regret": mean(t["cue_mean_regret"] for t in templates),
            "paired_cue_regret_template_range": [min(t["cue_mean_regret"] for t in templates), max(t["cue_mean_regret"] for t in templates)]}


def frozen():
    locked = json.loads(LOCK.read_bytes())
    for path, expected in locked["sha256"].items():
        if digest((HERE / path).read_bytes()) != expected:
            raise SystemExit(f"Freeze mismatch in {path}")
    cases, requests = read_rows(HERE / "stress_cases.jsonl"), read_rows(HERE / "stress_requests.jsonl")
    assert (cases, requests) == make_bank()
    return cases, requests, validate(cases, requests)


def freeze():
    if LOCK.exists():
        raise SystemExit("Stress budget already frozen")
    cases, requests = make_bank()
    validate(cases, requests)
    write_rows(HERE / "stress_cases.jsonl", cases)
    write_rows(HERE / "stress_requests.jsonl", requests)
    lock = {"seed": SEED, "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
            "sha256": {path: digest((HERE / path).read_bytes()) for path in FILES}}
    LOCK.write_bytes(encode(lock) + b"\n")


def collect():
    if run.RECORDS.exists() and run.RECORDS.stat().st_size:
        raise SystemExit("The primary panel has consumed the acquisition allocation.")
    PROVIDERS["qwen"]["endpoint"] = endpoint(os.environ.get("QWEN_API_REGION", "").strip(),
                                             os.environ.get("QWEN_WORKSPACE_ID", "").strip())
    run.ROOT, run.RECORDS, run.verify = HERE, RECORDS, frozen
    run.main()


def audit():
    cases, requests, comparison = frozen()
    records = read_rows(RECORDS) if RECORDS.exists() else []
    report = {"requests_frozen": len(requests), "provider_attempts": len(records),
              "offline_comparison": comparison, "provider_results": run.score(cases, records)}
    (HERE / "stress_results.json").write_bytes(json.dumps(report, indent=2, sort_keys=True).encode() + b"\n")
    print(f"Verified {len(requests)} frozen requests, cue {comparison['cue_correct']}/16, {len(records)} provider attempts.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--freeze"]:
        freeze()
    elif sys.argv[1:] == ["--collect"]:
        collect()
        audit()
    elif not sys.argv[1:]:
        audit()
    else:
        raise SystemExit("Use no argument to audit, --freeze once, or --collect within the shared acquisition budget.")
