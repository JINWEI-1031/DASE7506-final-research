"""Prospectively replicate calibration with the original frozen fit and fresh clusters."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from random import Random
from statistics import mean

from run import ROOT, file_hash, interval, verify_design, write_json
from simulation import SPLITS, compatible_indices, difference, outcomes, scenarios
from policies import logloss, predict

NEW_SEEDS = tuple(range(75114000, 75114080))
BOOTSTRAP_SEED = 75114901
DRAWS = 4000
WORLDS = ("stable", "swapped")
METRICS = ("logloss_reduction_vs_independent", "brier_reduction_vs_independent",
           "utility_gain_vs_independent", "utility_gain_vs_selected")


def design(frozen_fit):
    return {"sha256": {name: file_hash(ROOT / name) for name in ("REPLICATION.md", "replicate.py", "freeze.json")},
            "frozen_fit_sha256": file_hash(frozen_fit), "seeds": list(NEW_SEEDS),
            "bootstrap_seed": BOOTSTRAP_SEED, "bootstrap_draws": DRAWS, "worlds": list(WORLDS)}


def build_rows(model, baseline):
    SPLITS["replication"] = NEW_SEEDS
    for scenario in scenarios("replication"):
        obs = scenario.observation
        acts, probability, weights, _ = predict(model, scenario.site, obs, scenario.entries, scenario.bitmap, scenario.point)
        for world in WORLDS:
            options = scenario.observe(world)
            mask = compatible_indices(scenario.entries, options)
            _, _, rescue = outcomes(obs, options)
            assert mask and all(scenario.bitmap[i] == rescue for i in mask)
            a, b = logloss(weights["joint"], mask), logloss(weights["independent"], mask)
            p, q = probability["joint"], probability["independent"]
            delta = difference(rescue, obs)
            yield {"world": world, "case": scenario.case, "cluster": scenario.cluster, "site": scenario.site,
                   "joint_logloss": a, "independent_logloss": b, "joint_rescue": p, "independent_rescue": q,
                   "rescue_observed": rescue, "joint_early": int(acts["joint"]),
                   "independent_early": int(acts["independent"]), "selected_early": int(acts[baseline]),
                   "increment_if_early": delta, "logloss_reduction_vs_independent": b - a,
                   "brier_reduction_vs_independent": (q - rescue) ** 2 - (p - rescue) ** 2,
                   "utility_gain_vs_independent": (acts["joint"] - acts["independent"]) * delta,
                   "utility_gain_vs_selected": (acts["joint"] - acts[baseline]) * delta}


def report(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["world"], row["cluster"]].append(row)
    assert all(len(groups[world, seed]) == 48 for world in WORLDS for seed in NEW_SEEDS)
    rng = Random(BOOTSTRAP_SEED)
    n = len(NEW_SEEDS)
    samples = [rng.choices(range(n), k=n) for _ in range(DRAWS)]
    scores = {world: {k: [mean(row[k] for row in groups[world, seed]) for seed in NEW_SEEDS] for k in METRICS}
              for world in WORLDS}
    scores["swapped_minus_stable"] = {k: [a - b for a, b in zip(scores["swapped"][k], scores["stable"][k])] for k in METRICS}
    return {world: {k: {"estimate": mean(values), "ci95": interval(values, samples)} for k, values in metrics.items()}
            for world, metrics in scores.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("freeze", "test"))
    parser.add_argument("--frozen-fit", type=Path, default=ROOT / "results" / "frozen_fit.json")
    parser.add_argument("--out", type=Path, default=ROOT / "replication_results")
    args = parser.parse_args()
    digest = verify_design(ROOT / "freeze.json")
    lock = ROOT / "replication_freeze.json"
    details = design(args.frozen_fit)
    assert all(not set(NEW_SEEDS).intersection(s) for s in SPLITS.values())
    if args.stage == "freeze":
        if lock.exists():
            raise SystemExit("Replication already frozen.")
        write_json(lock, details)
        return
    if json.loads(lock.read_text()) != details:
        raise SystemExit("Frozen replication inputs changed.")
    original = json.loads(args.frozen_fit.read_text())
    if original["design_sha256"] != digest:
        raise SystemExit("The original fit differs from the frozen design.")
    model = original["model"]
    model["joint"] = {int(site): p for site, p in model["joint"].items()}
    baseline = original["selection"]["best_comparator"]
    rows = list(build_rows(model, baseline))
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "pairs.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    write_json(args.out / "summary.json", {"selected_baseline": baseline, "worlds": report(rows)})


if __name__ == "__main__":
    main()
