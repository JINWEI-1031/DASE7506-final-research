"""Post hoc generated-law payoff ceiling and incremental probe costs."""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from random import Random
from statistics import mean

from run import ROOT, BOOTSTRAP_DRAWS, BOOTSTRAP_SEED, interval, write_json
from simulation import difference


def payback(cost, comparison):
    gain = comparison["delta_utility"]
    lower, upper = comparison["ci95_utility"]
    return {"transfer_cost": cost,
            "point_contracts": math.ceil(cost / gain) if gain > 0 else None,
            "best_ci95_contracts": math.ceil(cost / upper) if upper > 0 else None,
            "worst_ci95_contracts": math.ceil(cost / lower) if lower > 0 else None}


def oracle_ceiling(path):
    values = defaultdict(lambda: defaultdict(list))
    contrasts = (("true_distribution", "independent"), ("joint", "independent"),
                 ("joint", "true_distribution"), ("joint", "hazard"))
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            law_delta = difference(row["probability"]["true_distribution"], row["observation"])
            for a, b in contrasts:
                diff = (row["act"][a] - row["act"][b]) * law_delta
                values[row["world"], f"{a}_minus_{b}"][row["cluster"]].append(diff)
    rng = Random(BOOTSTRAP_SEED)
    n = len(next(iter(values.values())))
    samples = [rng.choices(range(n), k=n) for _ in range(BOOTSTRAP_DRAWS)]
    groups = defaultdict(dict)
    for (world, contrast), clusters in values.items():
        paired = [mean(v) for _, v in sorted(clusters.items())]
        groups[world][contrast] = {"expected_delta": mean(paired), "ci95": interval(paired, samples)}
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    source = args.results
    summary = json.loads((source / "summary.json").read_text())
    selected = summary["best_validation_comparator"]
    assert selected == "hazard", "Incremental probe-cost calculation assumes validation-only hazard tuning."
    stable = summary["worlds"]["stable"]["comparisons"]
    with (source / "train_probes.jsonl").open(encoding="utf-8") as handle:
        training = math.fsum(json.loads(line)["charge_at_primary"] for line in handle)
    full = json.loads((source / "frozen_fit.json").read_text())["diagnostic_transfer_charge"]
    write_json(source / "diagnostics.json", {"type": "post_hoc_generated_law_diagnostic_and_cost_accounting",
               "conditional_generated_law_expected_payoff": oracle_ceiling(source / "test_pairs.jsonl"),
               "probe_amortization": {"incremental_joint_vs_validation_only_hazard": payback(training, stable[selected]),
                                      "gross_required_joint_vs_validation_only_hazard": payback(full, stable[selected]),
                                      "incremental_joint_vs_no_history_independence": payback(full, stable["independent"]),
                                      "already_available_complete_logs_incremental_transfer": 0.}})


if __name__ == "__main__":
    main()
