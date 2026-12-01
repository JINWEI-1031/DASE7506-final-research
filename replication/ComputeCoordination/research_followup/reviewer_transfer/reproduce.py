"""Reproduce the full bank, the frozen provider subset and exploratory margin ranges."""

import json
from random import Random
from statistics import mean

from cohort_design import ACTIONS, KINDS, PROVIDERS, ROOT, verify
from collect_live import checked_records
from margin_sensitivity import margin_report
import score
from score_heldout import AMENDMENT, manifest, with_opening_gate


def write_report(filename, value):
    (ROOT / filename).write_bytes(json.dumps(value, indent=2, sort_keys=True).encode() + b"\n")


def cluster_contrast(rows):
    """Use the frozen percentile calculation with pre-grouped float vectors."""
    rng = Random(score.BOOTSTRAP_SEED)
    kinds = {row["kind"]: [] for row in rows}
    for index, row in enumerate(rows):
        kinds[row["kind"]].append(index)
    samples = [[rng.choice(group) for group in kinds.values() for _ in group]
               for _ in range(score.BOOTSTRAP_DRAWS)]
    return {metric: vector_contrast([row[metric] for row in rows], samples)
            for metric in ("accuracy_difference", "utility_difference")}


def vector_contrast(values, samples):
    n = len(values)
    estimates = sorted(sum(values[index] for index in sample) / n for sample in samples)
    return {"mean": mean(values), "ci95": [score.percentile(estimates, p) for p in (0.025, 0.975)]}


def evaluate(templates):
    output = []
    for template in templates:
        corners = [score.assess(template, condition) for condition in template["conditions"]]
        for index, corner in enumerate(corners):
            assert corner["choices"]["marginal_independence"] == corners[index ^ 1]["choices"]["marginal_independence"]
        output.append({"id": template["id"], "kind": template["kind"], "seat": template["seat"], "corners": corners})
    assert sum(len(template["corners"]) for template in output) == 224
    return output


def design_audit(evaluation):
    outcomes = []
    for template in evaluation:
        corners = template["corners"]
        kind = template["kind"]
        oracle = [corner["choices"]["exact_rescue"] for corner in corners]
        cell = [corner["choices"]["best_single_rescue"] for corner in corners]
        rescue_counts = [corner["rescue_cells"] for corner in corners]
        outcomes.append({"id": template["id"], "kind": kind, "seat": template["seat"],
                         "corners": [corner["corner"] for corner in corners],
                         "utility_advantage_of_early": [corner["delta"] for corner in corners],
                         "expected_early_corners": 2 if kind in ("opening", "split") else 1,
                         "observed_early_corners": sum(oracle), "early_oracle": oracle,
                         "physical_reversals": sum(oracle[i] != oracle[i + 2] for i in range(2)),
                         "joint_count_reversals": sum(oracle[i] != oracle[i + 1] for i in (0, 2)),
                         "best_single_rescue_early": cell, "rescue_cells": rescue_counts,
                         "split_expected_two_rescue_cells_all_corners": all(n == 2 for n in rescue_counts) if kind == "split" else None,
                         "split_expected_single_cell_always_wait": not any(cell) if kind == "split" else None})
    return {"templates": len(outcomes), "corners": sum(len(row["corners"]) for row in outcomes),
            "expected_early_count_met": sum(row["expected_early_corners"] == row["observed_early_corners"] for row in outcomes),
            "expected_early_count_failed": [row["id"] for row in outcomes if row["expected_early_corners"] != row["observed_early_corners"]],
            "observed_early": sum(row["observed_early_corners"] for row in outcomes),
            "physical_reversals": sum(row["physical_reversals"] for row in outcomes),
            "joint_count_reversals": sum(row["joint_count_reversals"] for row in outcomes),
            "split_templates_two_rescue_cells_at_every_corner": sum(row["split_expected_two_rescue_cells_all_corners"] is True for row in outcomes),
            "split_templates_single_cell_always_wait": sum(row["split_expected_single_cell_always_wait"] is True for row in outcomes),
            "by_mechanism": {kind: {
                "early_oracle_corners": sum(row["observed_early_corners"] for row in outcomes if row["kind"] == kind),
                "physical_reversals": sum(row["physical_reversals"] for row in outcomes if row["kind"] == kind),
                "joint_count_reversals": sum(row["joint_count_reversals"] for row in outcomes if row["kind"] == kind),
            } for kind in dict.fromkeys(row["kind"] for row in outcomes)},
            "by_template": outcomes}


def paired_live_baselines(live_subset, records):
    result = {}
    for provider in PROVIDERS:
        valid = {(row["contract"], row["arm"]): row["action"] for row in records
                 if row["status"] == "scorable" and row["provider"] == provider}
        clusters = {name: [] for name in score.BASELINES}
        for template in live_subset:
            corners = template["corners"]
            keys = [(template["id"], corner["corner"]) for corner in corners]
            if any(key not in valid for key in keys):
                continue
            early = ACTIONS[template["seat"]]
            model_errors = [(valid[key] == early) != corner["choices"]["exact_rescue"]
                            for key, corner in zip(keys, corners)]
            for policy, rows in clusters.items():
                baseline_errors = [corner["choices"][policy] != corner["choices"]["exact_rescue"] for corner in corners]
                differences = [int(model) - int(simple) for model, simple in zip(model_errors, baseline_errors)]
                rows.append({"kind": template["kind"], "accuracy_difference": mean(differences),
                             "utility_difference": mean(gap * abs(corner["delta"]) for gap, corner in zip(differences, corners))})
        result[provider] = {name: cluster_contrast(rows) if rows else None for name, rows in clusters.items()}
    return result


def validate_opening_adapter():
    if manifest() != json.loads(AMENDMENT.read_bytes()):
        raise SystemExit("Opening-gate amendment hash mismatch.")
    score.run_branch = with_opening_gate


def main():
    validate_opening_adapter()
    score.contrast = cluster_contrast
    templates, requests = verify()
    evaluation = evaluate(templates)
    live_ids = {request["contract"] for request in requests}
    live_subset = [template for template in evaluation if template["id"] in live_ids]
    providers = score.live_summary(evaluation, requests)
    subsets = {"all": evaluation, "live_assigned": live_subset,
               **{kind: [row for row in evaluation if row["kind"] == kind] for kind in KINDS}}
    comparisons = {name: {policy: score.summarize_policy(subset, policy) for policy in score.BASELINES}
                   for name, subset in subsets.items()}
    corners = [corner for template in evaluation for corner in template["corners"]]
    records, _ = checked_records(requests)
    results = {"templates": len(templates), "corners": len(corners), "bootstrap_draws": score.BOOTSTRAP_DRAWS,
               "branches_compared": len(corners) * 8, "minimum_absolute_margin": min(abs(c["delta"]) for c in corners),
               "observed_branch_types": {"rescue": sum(c["rescue_cells"] for c in corners),
                                         "both_finish": sum(c["both_finish_cells"] for c in corners),
                                         "neither_finish": sum(c["neither_finish_cells"] for c in corners)},
               "policy_comparisons": comparisons, "optional_live_panel": providers,
               "live_complete_templates_baseline_minus_model": paired_live_baselines(live_subset, records),
               "design_audit": {"full": design_audit(evaluation), "live_assigned": design_audit(live_subset)}}
    write_report("results.json", results)
    write_report("margin_sensitivity.json", margin_report(evaluation, live_ids, records))
    print(f"Verified {len(corners) * 8} branch pairs across {len(corners)} corners and {len(templates)} templates.")
    print(f"Verified {len(records)}/{len(requests)} provider terminal records.")


if __name__ == "__main__":
    main()
