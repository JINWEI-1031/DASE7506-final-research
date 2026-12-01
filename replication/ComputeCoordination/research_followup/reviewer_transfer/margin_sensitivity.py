"""Review-directed threshold sensitivity on frozen, unaltered contract margins."""

from collections import Counter
from itertools import product
from statistics import mean

from cohort_design import ACTIONS, PROVIDERS, verify
from collect_live import checked_records
import score

THRESHOLDS = (0, 0.05, 0.10, 0.20)


def metric(tagged, predicted):
    differences = [abs(corner["delta"]) if predicted(template, corner) != corner["choices"]["exact_rescue"] else 0
                   for template, corner in tagged]
    errors = sum(cost > 0 for cost in differences)
    return {"corners": len(differences), "correct": len(differences) - errors,
            "accuracy": 1 - errors / len(differences) if differences else None,
            "mean_regret": mean(differences) if differences else None}


def support(rows):
    counts = Counter(template["id"] for template, _ in rows)
    return {"corners": len(rows), "templates_represented": len(counts),
            "templates_all_four_corners": sum(n == 4 for n in counts.values())}


def margin_report(evaluation, live_set, records):
    full = [(template, corner) for template in evaluation for corner in template["corners"]]
    live = [(template, corner) for template, corner in full if template["id"] in live_set]
    margin = {}
    policies = ("exact_rescue", *score.BASELINES)
    for cohort, threshold in product(("full", "live_assigned"), THRESHOLDS):
        sample = full if cohort == "full" else live
        selected = [(template, corner) for template, corner in sample if abs(corner["delta"]) >= threshold]
        excluded = [(template, corner) for template, corner in sample if abs(corner["delta"]) < threshold]
        entry = {"assigned": support(selected), "excluded": support(excluded),
                 "reference_early": sum(corner["choices"]["exact_rescue"] for _, corner in selected),
                 "baselines": {policy: metric(selected, lambda template, corner: corner["choices"][policy])
                               for policy in policies}}
        for provider in PROVIDERS if cohort == "live_assigned" else ():
            valid = {(row["contract"], row["arm"]): row["action"] for row in records
                     if row["status"] == "scorable" and row["provider"] == provider}
            scored = [(template, corner) for template, corner in selected if (template["id"], corner["corner"]) in valid]
            entry[provider] = {
                "scorable": support(scored),
                "model": metric(scored, lambda template, corner:
                                valid[(template["id"], corner["corner"])] == ACTIONS[template["seat"]]),
                "paired_baselines": {name: metric(scored, lambda template, corner: corner["choices"][name])
                                     for name in policies},
            }
        margin.setdefault(cohort, {})[f"{threshold:.2f}"] = entry
    return {"analysis": "Exploratory reviewer-requested sensitivity after the unfiltered headline was observed.",
            "inclusion": "Absolute exact expected utility difference at least the displayed threshold.",
            "cohorts": margin}



if __name__ == "__main__":
    from reproduce import evaluate, validate_opening_adapter, write_report

    validate_opening_adapter()
    templates, requests = verify()
    evaluated = evaluate(templates)
    records, _ = checked_records(requests)
    live_set = {request["contract"] for request in requests}
    write_report("margin_sensitivity.json", margin_report(evaluated, live_set, records))
