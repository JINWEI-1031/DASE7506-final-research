"""Offline expected-utility and information-intervention analysis."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from random import Random
from statistics import mean

from design import ARMS, BOOTSTRAP_DRAWS, BOOTSTRAP_SEED, ROOT, expected, optimal, outcomes, verify
from evaluate import quantile, validate_capture
from study import write_jsonl

WORLD_NAMES = ("joint_a", "joint_b")
ARMS_TO_REPORT = ("marginal", "reference", "joint")
EPSILON = 1e-9


def guarded_action(cells, early):
    endpoint_scores = [expected(cells, weights) for weights in ([8, 0, 0, 8], [0, 8, 8, 0])]
    endpoint_advantages = [scores[early] - scores["wait"] for scores in endpoint_scores]
    lower, upper = min(endpoint_advantages), max(endpoint_advantages)
    action = early if lower > EPSILON else "wait" if upper < -EPSILON else None
    return action, [lower, upper]


def make_score(case, records):
    case_id = case["case"]
    cells = outcomes(case["snapshot"], case["delays"], case["authorization"])
    early = ARMS[case["seat"]]
    certificate, bounds = guarded_action(cells, early)
    counts = case["probability_counts"]
    exact_prior = optimal(expected(cells, counts["reference"]))
    scores = {world: expected(cells, counts[world]) for world in WORLD_NAMES}
    exact_joint = {world: optimal(values) for world, values in scores.items()}
    observed = {
        "marginal": {world: records[f"{case_id}-marginal"]["action"] for world in WORLD_NAMES},
        "reference": {world: records[f"{case_id}-reference"]["action"] for world in WORLD_NAMES},
        "joint": {world: records[f"{case_id}-{world}"]["action"] for world in WORLD_NAMES},
    }
    sources = {"marginal": ("marginal",), "reference": ("reference",), "joint": WORLD_NAMES}
    best = mean(scores[world][action] for world, action in exact_joint.items())
    prior = mean(scores[world][exact_prior] for world in WORLD_NAMES)
    modes = {}
    for mode, choices in observed.items():
        captured = [records[f"{case_id}-{entry}"] for entry in sources[mode]]
        utility = mean(scores[world][choices[world]] for world in WORLD_NAMES)
        guard = utility if certificate is None else mean(scores[world][certificate] for world in WORLD_NAMES)
        available_best = best if mode == "joint" else prior
        modes[mode] = {
            "actions": choices, "expected_utility": utility, "full_information_regret": best - utility,
            "available_information_regret": available_best - utility,
            "guard_utility": guard, "guard_available_information_regret": available_best - guard,
            "guard_change": guard - utility,
            "oracle_world_matches": sum(choices[world] == exact_joint[world] for world in WORLD_NAMES),
            "prior_action_matches": sum(choices[world] == exact_prior for world in WORLD_NAMES),
            "both_worlds_correct": choices == exact_joint,
            "world_action_changes": choices["joint_a"] != choices["joint_b"],
            "captured_calls": len(captured), "bypass_calls": len(captured) if certificate else 0,
            "captured_tokens": sum(row["usage"]["total_tokens"] for row in captured),
            "bypass_tokens": sum(row["usage"]["total_tokens"] for row in captured) if certificate else 0,
        }
    return {
        "case": case_id, "seat": case["seat"], "profile": case["profile"],
        "exact_prior_action": exact_prior, "exact_joint_actions": exact_joint, "world_scores": scores,
        "exact_prior_utility": prior, "exact_joint_utility": best, "value_of_information": best - prior,
        "modes": modes, "certificate": certificate, "certificate_bounds": bounds,
    }


def intervals(rows, contrasts):
    strata = defaultdict(list)
    for index, row in enumerate(rows):
        strata[(row["seat"], row["profile"])].append(index)
    rng = Random(BOOTSTRAP_SEED)
    samples = [
        [rng.choice(indexes) for indexes in strata.values() for _ in indexes]
        for _ in range(BOOTSTRAP_DRAWS)
    ]
    result = {}
    for key, values in contrasts.items():
        distribution = sorted(sum(values[index] for index in sample) / len(rows) for sample in samples)
        result[key] = {"mean": mean(values), "ci95": [quantile(distribution, .025), quantile(distribution, .975)]}
    return result


def summarize(rows):
    modes = {}
    contrasts = {}
    for name in ARMS_TO_REPORT:
        scores = [row["modes"][name] for row in rows]
        modes[name] = {
            **{f"mean_{key}": mean(entry[key] for entry in scores) for key in
               ("expected_utility", "full_information_regret", "available_information_regret",
                "guard_utility", "guard_available_information_regret")},
            **{key: sum(entry[key] for entry in scores) for key in
               ("oracle_world_matches", "prior_action_matches", "both_worlds_correct",
                "world_action_changes", "captured_calls", "bypass_calls", "captured_tokens", "bypass_tokens")},
        }
        contrasts[f"guard_gain_{name}"] = [row["modes"][name]["guard_change"] for row in rows]
    for arm in ("marginal", "reference"):
        contrasts[f"joint_minus_{arm}"] = [
            row["modes"]["joint"]["expected_utility"] - row["modes"][arm]["expected_utility"] for row in rows
        ]
    contrasts["exact_value_of_information"] = [row["value_of_information"] for row in rows]
    return {
        "templates": len(rows), "worlds": 2 * len(rows), "modes": modes,
        "mean_exact_joint": mean(row["exact_joint_utility"] for row in rows),
        "mean_exact_prior": mean(row["exact_prior_utility"] for row in rows),
        "certificates": dict(Counter(row["certificate"] or "ambiguous" for row in rows)),
        "paired_template_intervals": intervals(rows, contrasts),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "raw")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    cases, requests = verify()
    records = {request["case"]: validate_capture(args.cache, request) for request in requests}
    if len({record["id"] for record in records.values()}) != len(requests):
        raise SystemExit("Provider response IDs must be unique across all requests.")
    rows = [make_score(case, records) for case in cases]
    groups = {"pooled": rows}
    for key in ("seat", "profile"):
        for value in dict.fromkeys(row[key] for row in rows):
            groups[value] = [row for row in rows if row[key] == value]
    usage = Counter()
    for record in records.values():
        usage.update({key: val for key, val in record["usage"].items() if type(val) is int})
    summary = {
        "requests": len(requests), "capture_attempt_counts": dict(Counter(row["attempts"] for row in records.values())),
        "capture_utc_min": min(row["captured_at_utc"] for row in records.values()),
        "capture_utc_max": max(row["captured_at_utc"] for row in records.values()),
        "models": dict(Counter(row["returned_model"] for row in records.values())),
        "system_fingerprints": dict(Counter(row["system_fingerprint"] or "unreported" for row in records.values())),
        "usage": dict(usage),
        "groups": {group: summarize(subset) for group, subset in groups.items()},
    }
    args.output.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.output / "templates.jsonl", rows)
    (args.output / "summary.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode("utf-8"))
    print(f"Evaluated {len(rows)} templates and {len(requests)} real response records.")


if __name__ == "__main__":
    main()
