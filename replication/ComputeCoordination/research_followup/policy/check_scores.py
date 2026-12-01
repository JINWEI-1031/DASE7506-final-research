"""Check the archived readout without importing the estimator or simulation."""

import csv
import json
import math
from pathlib import Path
from statistics import mean
import sys


def check(folder):
    with (folder / "cluster_scores.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    scores = {(int(row["cluster"]), row["regime"], row["method"]): row for row in rows}
    assert len(scores) == len(rows) == 80 * 7 * 7
    assert len({r["test_seed"] for r in rows}) == len({r["calibration_seed"] for r in rows}) == 80
    assert {r["test_seed"] for r in rows}.isdisjoint(r["calibration_seed"] for r in rows)
    regimes = ("0", "0.25", "0.5", "0.75", "1")
    methods = ("label_blind", "historical", "hazard", "independent", "adaptive4", "adaptive16")
    for i in range(80):
        for r in regimes + ("independent", "site1_only"):
            best = float(scores[i, r, "oracle"]["expected_gain_vs_wait"])
            for method in methods:
                row = scores[i, r, method]
                gain = float(row["expected_gain_vs_wait"])
                assert gain <= best + 1e-10
                assert math.isclose(gain - float(row["probe_charge"]) / 1000, float(row["net_expected"]), abs_tol=1e-12)
                if r in regimes and method in methods[:4]:
                    a = float(scores[i, "0", method]["expected_gain_vs_wait"])
                    b = float(scores[i, "1", method]["expected_gain_vs_wait"])
                    assert math.isclose(gain, a + float(r) * (b - a), abs_tol=1e-11)
    summary = json.loads((folder / "summary.json").read_text())["primary"]
    for field, col in (("expected_gross", "expected_gain_vs_wait"), ("expected_net", "net_expected"),
                       ("realized_net", "net_realized"), ("differential_probe_cost", "probe_charge")):
        estimate = mean(float(scores[i, r, "adaptive16"][col]) - float(scores[i, r, "label_blind"][col])
                        for i in range(80) for r in regimes)
        assert math.isclose(estimate, summary[field], abs_tol=1e-12)
    assert math.ceil(summary["differential_probe_cost"] / summary["expected_gross"]) == summary["simple_payback_contracts"]
    print(f"Verified {len(rows)} scores, endpoint arithmetic, fixed-policy interpolation and oracle bounds.")


if __name__ == "__main__":
    check(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "results")
