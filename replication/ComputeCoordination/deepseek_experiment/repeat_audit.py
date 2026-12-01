"""Offline audit of one supplementary capture using the exact frozen requests."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from random import Random
from statistics import mean

from evaluate import execute_action, forecast_policies, quantile, utility, validate_capture
from simulator import Task
from study import ARMS, BOOTSTRAP_DRAWS, BOOTSTRAP_SEED, PACKET_PRICE, ROOT, verify, write_jsonl


def capture_details(records):
    usage = Counter()
    for raw in records:
        usage.update({key: val for key, val in raw["usage"].items() if type(val) is int})
    return {
        "capture_utc_min": min(raw["captured_at_utc"] for raw in records),
        "capture_utc_max": max(raw["captured_at_utc"] for raw in records),
        "models": dict(Counter(raw["returned_model"] for raw in records)),
        "system_fingerprints": dict(Counter(raw["system_fingerprint"] or "unreported" for raw in records)),
        "response_id_count": len({raw["id"] for raw in records}),
        "usage_sum": dict(usage),
    }


def paired(case, first, repeat):
    task = Task(**case["realization"])
    first_outcome = execute_action(task, first["action"])
    repeat_outcome = execute_action(task, repeat["action"])
    first_utility = utility(first_outcome, PACKET_PRICE)
    repeat_utility = utility(repeat_outcome, PACKET_PRICE)
    policies, advantages = forecast_policies(case, ARMS[case["seat"]])
    exact_action = policies["exact_forecast"]
    gap = abs(advantages["exact_forecast"])
    return {
        "case": case["case"], "seat": case["seat"], "transport": case["transport"],
        "contract": case["contract"], "primary_action": first["action"],
        "repeat_action": repeat["action"], "primary_utility": first_utility,
        "repeat_utility": repeat_utility,
        "utility_delta": round(repeat_utility - first_utility, 12),
        "commit_delta": int(repeat_outcome["finished"] is not None) -
                        int(first_outcome["finished"] is not None),
        "agreement": int(first["action"] == repeat["action"]),
        "exact_forecast_action": exact_action,
        "exact_expected_gap": gap,
    }


def expected_regret(rows, action_key):
    early_excess = [row for row in rows if row[action_key] != "wait" and
                    row["exact_forecast_action"] == "wait"]
    early_missed = [row for row in rows if row[action_key] == "wait" and
                    row["exact_forecast_action"] != "wait"]
    agreement = len(rows) - len(early_excess) - len(early_missed)
    return {
        "mean_expected_regret": sum(row["exact_expected_gap"] for row in early_excess + early_missed) / len(rows),
        "exact_action_agreement": agreement,
        "exact_action_agreement_rate": agreement / len(rows),
        "excess_early": len(early_excess),
        "missed_early": len(early_missed),
    }


def summarize(rows):
    strata = defaultdict(list)
    for index, row in enumerate(rows):
        strata[(row["seat"], row["transport"], row["contract"])].append(index)
    rng = Random(BOOTSTRAP_SEED)
    n = len(rows)
    comparisons = {}
    for metric in ("utility_delta", "commit_delta"):
        values = [row[metric] for row in rows]
        bootstrap = []
        rng.seed(BOOTSTRAP_SEED)
        for _ in range(BOOTSTRAP_DRAWS):
            draws = (rng.choice(indices) for indices in strata.values() for _ in indices)
            bootstrap.append(sum(values[index] for index in draws) / n)
        bootstrap.sort()
        comparisons[metric] = {
            "mean": mean(values), "ci95": [quantile(bootstrap, 0.025), quantile(bootstrap, 0.975)],
        }
    transitions = Counter((row["primary_action"], row["repeat_action"]) for row in rows)
    agreement = sum(row["agreement"] for row in rows)
    delta = [row["utility_delta"] for row in rows]
    return {
        "n": n, "agreement": agreement, "agreement_rate": agreement / n,
        "transitions": [
            {"primary": first, "repeat": repeat, "count": count}
            for (first, repeat), count in sorted(transitions.items())
        ],
        "comparisons": comparisons,
        "minimum_utility_delta": min(delta), "maximum_utility_delta": max(delta),
        "utility_improved": sum(value > 0 for value in delta),
        "utility_worsened": sum(value < 0 for value in delta),
        "utility_unchanged": delta.count(0),
        "expected_regret_diagnostic": {
            "primary": expected_regret(rows, "primary_action"),
            "repeat": expected_regret(rows, "repeat_action"),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--primary", type=Path, default=ROOT / "raw")
    parser.add_argument("--repeat", type=Path, default=ROOT / "repeat_raw")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    if args.primary.resolve() == args.repeat.resolve():
        parser.error("Provide separate primary and repeat capture directories.")
    cases, requests = verify()
    first_records = [validate_capture(args.primary, request) for request in requests]
    repeat_records = [validate_capture(args.repeat, request) for request in requests]
    first_details = capture_details(first_records)
    repeat_details = capture_details(repeat_records)
    n = len(cases)
    if first_details["response_id_count"] != n or repeat_details["response_id_count"] != n:
        raise SystemExit("Response IDs must be unique within each capture.")
    primary_ids = {raw["id"] for raw in first_records}
    repeat_ids = {raw["id"] for raw in repeat_records}
    primary_request_ids = {raw["provider_request_id"] for raw in first_records if raw["provider_request_id"]}
    repeat_request_ids = {raw["provider_request_id"] for raw in repeat_records if raw["provider_request_id"]}
    rows = [paired(case, first, repeat) for case, first, repeat in zip(cases, first_records, repeat_records)]
    summary = {
        "primary_capture": first_details,
        "repeat_capture": repeat_details,
        "provider_response_ids_shared": len(primary_ids & repeat_ids),
        "provider_request_ids_primary_available": sum(bool(raw["provider_request_id"]) for raw in first_records),
        "provider_request_ids_repeat_available": sum(bool(raw["provider_request_id"]) for raw in repeat_records),
        "provider_request_ids_primary_distinct": len(primary_request_ids),
        "provider_request_ids_repeat_distinct": len(repeat_request_ids),
        "provider_request_ids_shared": len(primary_request_ids & repeat_request_ids),
        "groups": {
            group: summarize([row for row in rows if group == "pooled" or row["seat"] == group])
            for group in ("pooled", *ARMS)
        },
    }
    args.output.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.output / "repeat_contracts.jsonl", rows)
    (args.output / "repeat_summary.json").write_bytes(
        (json.dumps(summary, indent=2) + "\n").encode("utf-8")
    )
    print(f"Exact action agreement: {summary['groups']['pooled']['agreement']}/{n}.")


if __name__ == "__main__":
    main()
