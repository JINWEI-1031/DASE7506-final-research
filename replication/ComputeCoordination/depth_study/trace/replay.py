"""Recalculate the external trace's point estimates from archived aggregate counts."""

import argparse
import hashlib
import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def close(actual, expected):
    if not math.isclose(actual, expected, rel_tol=0, abs_tol=1e-12):
        raise ValueError(f"Archived result differs from aggregate counts: {actual} != {expected}")


def score(rows, size, price):
    means = {}
    for policy, row in rows.items():
        sent, rescued = row["act_early_count"], row["rescue_count"]
        if row["probes"] != size or not 0 <= rescued <= sent <= size:
            raise ValueError(f"Invalid aggregate counts for {policy}")
        close(row["act_early_fraction"], sent / size)
        close(row["rescue_fraction"], rescued / size)
        if sent:
            close(row["rescue_given_early"], rescued / sent)
        elif row["rescue_given_early"] is not None:
            raise ValueError(f"Unexpected conditional rescue fraction for {policy}")
        means[policy] = (100 * rescued - price * sent) / (100 * size)
        close(row["priced_payoff_per_probe"], means[policy])
    return means


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT, help="Directory for offline_check.json")
    args = parser.parse_args()
    archived = json.loads((ROOT / "results.json").read_text(encoding="utf-8"))
    source = json.loads((ROOT / "source.json").read_text(encoding="utf-8"))
    plan_hash = hashlib.sha256((ROOT / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if archived["trace"] != source or archived["plan_sha256"] != plan_hash:
        raise ValueError("Trace source or analysis plan differs from the recorded provenance")
    splits = archived["splits"]
    cases = splits["holdout"]["probes"]
    weeks = splits["holdout"]["weeks"]
    checked = {}
    for order in ("real_order", "calendar_stratified_shuffle_refit", "calendar_stratified_shuffle_fixed_actions"):
        checked[order] = {}
        for price, section in archived[order].items():
            holdout = score(section["holdout"], cases, int(price))
            contrast = section["full_history_contrast"]
            baseline = contrast["versus"]
            if "selection" in section:
                selected = score(section["selection"], splits["selection"]["probes"], int(price))
                if baseline != max((p for p in selected if p != "full_history"), key=selected.__getitem__):
                    raise ValueError(f"Selection-period comparator differs at price {price}")
            elif baseline != checked["real_order"][price]["versus"]:
                raise ValueError(f"Fixed-action comparator differs at price {price}")
            if contrast["holdout_weeks"] != weeks:
                raise ValueError(f"Holdout block count differs at price {price}")
            delta = holdout["full_history"] - holdout[baseline]
            close(contrast["difference_per_probe"], delta)
            checked[order][price] = {"versus": baseline, "difference_per_probe": delta, "holdout_weeks": weeks}

    summary = {
        "method": "Point estimates use archived aggregate counts. Block intervals use the separate raw-trace replay.",
        "holdout_probes": cases,
        "primary_price_hundredths": archived["primary_price"],
        "checked_contrasts": checked,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "offline_check.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Recomputed trace point estimates on {cases} archived holdout probes")


if __name__ == "__main__":
    main()
