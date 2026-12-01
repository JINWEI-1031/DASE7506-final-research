"""Evaluate paid timing probes under graded reversal of a historical association."""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
from random import Random
import sys

for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
    os.environ[name] = "1"

import numpy as np

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
POLICY = PROJECT / "depth_study" / "policy"
sys.path.insert(0, str(POLICY))
from policies import ambiguity, expected, hazard_pick
from simulation import (CELLS, SHAPE, SPLITS, UNIFORM, compatible_indices, difference,
                        outcomes, projected_cell, scenarios, world_distribution)

GRID = (0., .25, .5, .75, 1.)
REGIMES = ("0", "0.25", "0.5", "0.75", "1", "independent", "site1_only")
METHODS = ("label_blind", "adaptive4", "adaptive16", "historical", "hazard", "independent", "oracle")
CELL_INDEX = {cell: i for i, cell in enumerate(CELLS)}
FIT = POLICY / "results" / "frozen_fit.json"
EXPECTED_FIT = "4f048033f0250c32275358df374aa082cae0c22b67d046744ca5c59f51b280f0"
HORIZON = 1000
CLUSTERS = 80
PREFIXES = 48


def fraction(regime, site):
    if regime == "site1_only":
        return float(site)
    if regime == "independent":
        return 0.
    return float(regime)


def average(a, b, weight):
    return (1 - weight) * a + weight * b


def get_law(regime, site):
    if regime == "independent":
        return UNIFORM
    w = fraction(regime, site)
    return [average(a, b, w) for a, b in zip(world_distribution("stable", site),
                                              world_distribution("swapped", site))]


def one_draw(scenario, regime, flip_draw):
    cell = scenario.independent_cell
    if regime != "independent" and scenario.switch_draw < .65:
        swapped = flip_draw < fraction(regime, scenario.site)
        cell = projected_cell(scenario.common_rank, scenario.site ^ swapped)
    return CELL_INDEX[cell]


def scenarios_for(seed):
    SPLITS["fresh_audit"] = (seed,)
    return list(scenarios("fresh_audit"))


def update_posterior(probes, regime, fitted):
    log_weights = np.zeros(len(GRID))
    fractions = {0: .5}
    charges = {0: 0.}
    charge = 0.
    for n, case in enumerate(probes, 1):
        draw = Random(case.case + "/direction").random()
        cell = CELLS[one_draw(case, regime, draw)]
        observed = tuple(values[rank] for values, rank in zip(case.entries, cell))
        mask = compatible_indices(case.entries, observed)
        mass_own = sum(fitted[case.site][i] for i in mask)
        mass_other = sum(fitted[1 - case.site][i] for i in mask)
        for i, w in enumerate(GRID):
            log_weights[i] += math.log(average(mass_own, mass_other, w))
        charge += -difference(0, case.observation)
        if n in (4, 16):
            posterior = np.exp(log_weights - max(log_weights))
            posterior /= posterior.sum()
            fractions[n] = float(posterior @ GRID)
            charges[n] = charge
    return fractions, charges


def evaluate_cluster(cluster, fitted, hazard, laws):
    calibration_seed = 75231000 + cluster
    test_seed = 75232000 + cluster
    all_probes = scenarios_for(calibration_seed)
    selected = Random(calibration_seed + 40000).sample(all_probes, 16)
    public_cases = scenarios_for(test_seed)
    assert len(public_cases) == PREFIXES
    posteriors = {r: update_posterior(selected, r, fitted) for r in REGIMES}
    totals = {(r, m): np.zeros(3) for r in REGIMES for m in METHODS}
    for case in public_cases:
        obs, bitmap, site = case.observation, case.bitmap, case.site
        own, other = (expected(bitmap, fitted[k]) for k in (site, 1 - site))
        nominal = expected(bitmap)
        bounds = sorted(difference(x, obs) for x in ambiguity(bitmap))
        hazard_action = hazard_pick(nominal, obs, hazard[f"{site}-{obs['seat']}"], bounds)
        flip_draw = Random(case.case + "/direction").random()
        for regime in REGIMES:
            fractions, _ = posteriors[regime]
            true_delta = difference(expected(bitmap, laws[regime, site]), obs)
            idx = one_draw(case, regime, flip_draw)
            observed_delta = difference(bitmap[idx], obs)
            if cluster == 0:
                # Cross-check the sampled branch against the actual event simulator.
                timing = tuple(v[k] for v, k in zip(case.entries, CELLS[idx]))
                assert outcomes(obs, timing)[2] == bitmap[idx]
            actions = {method: difference(average(own, other, fractions[n]), obs) > 1e-12
                       for method, n in (("label_blind", 0), ("adaptive4", 4), ("adaptive16", 16))}
            actions.update(historical=difference(own, obs) > 1e-12, hazard=hazard_action,
                           independent=difference(nominal, obs) > 1e-12, oracle=true_delta > 1e-12)
            for method, action in actions.items():
                if action:
                    totals[regime, method] += (true_delta, observed_delta, 1)
    rows = []
    for regime in REGIMES:
        fractions, charges = posteriors[regime]
        for method in METHODS:
            n = {"adaptive4": 4, "adaptive16": 16}.get(method, 0)
            expected_gain, realized_gain, early_rate = totals[regime, method] / PREFIXES
            rows.append(dict(cluster=cluster, calibration_seed=calibration_seed, test_seed=test_seed,
                             regime=regime, method=method, expected_gain_vs_wait=expected_gain,
                             realized_gain_vs_wait=realized_gain, early_rate=early_rate, probe_charge=charges[n],
                             posterior_mean_reversal=fractions[n] if method in METHODS[:3] else "",
                             net_expected=expected_gain - charges[n] / HORIZON,
                             net_realized=realized_gain - charges[n] / HORIZON))
    return rows


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows, output):
    index = {(row["cluster"], row["regime"], row["method"]): row for row in rows}
    assert len(index) == CLUSTERS * len(REGIMES) * len(METHODS)
    rng = np.random.default_rng(75233901)
    draws = rng.integers(0, CLUSTERS, (4000, CLUSTERS))

    def interval(values):
        estimates = values[draws].mean(axis=1)
        lo, hi = np.quantile(estimates, (.025, .975))
        return [float(values.mean()), float(lo), float(hi)]

    contrasts = []
    for label, regimes in [("balanced_five", REGIMES[:5]), *((r, (r,)) for r in REGIMES)]:
        for method, baseline in (("adaptive16", "label_blind"), ("adaptive16", "hazard"),
                                 ("adaptive4", "label_blind"), ("adaptive16", "adaptive4"),
                                 ("historical", "hazard"), ("adaptive16", "independent"),
                                 ("oracle", "adaptive16")):
            def paired(column):
                return np.array([np.mean([index[i, r, method][column] - index[i, r, baseline][column]
                                          for r in regimes]) for i in range(CLUSTERS)])

            expected_gain = paired("expected_gain_vs_wait")
            charge = paired("probe_charge")
            row = dict(regime=label, method=method, baseline=baseline,
                       differential_probe_cost=float(charge.mean()),
                       simple_payback_contracts=(math.ceil(charge.mean() / expected_gain.mean())
                                                 if charge.mean() > 0 and expected_gain.mean() > 0 else None))
            for key, x in (("expected_gross", expected_gain), ("expected_net", paired("net_expected")),
                           ("realized_net", paired("net_realized"))):
                row[key], row[key + "_lo"], row[key + "_hi"] = interval(x)
            contrasts.append(row)
    write_rows(output / "contrasts.csv", contrasts)
    primary = contrasts[0]
    summary = dict(primary=primary, primary_positive_lower_bound=primary["expected_net_lo"] > 0,
                   heldout_contracts=CLUSTERS * PREFIXES, unique_probes=CLUSTERS * 16, regimes=REGIMES,
                   horizon=HORIZON, frozen_fit_sha256=EXPECTED_FIT,
                   protocol_sha256=hashlib.sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest())
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args()
    assert hashlib.sha256(FIT.read_bytes()).hexdigest() == EXPECTED_FIT
    model = json.loads(FIT.read_text())
    assert model["selection"]["best_comparator"] == "hazard"
    fitted = {int(k): v for k, v in model["model"]["joint"].items()}
    laws = {(regime, site): get_law(regime, site) for regime in REGIMES for site in (0, 1)}
    for law in laws.values():
        assert abs(sum(law) - 1) < 1e-9
        for axis, size in enumerate(SHAPE):
            for rank in range(size):
                assert abs(sum(p for p, c in zip(law, CELLS) if c[axis] == rank) - 1 / size) < 1e-9
    rows = []
    for cluster in range(CLUSTERS):
        rows.extend(evaluate_cluster(cluster, fitted, model["model"]["hazard"], laws))
    args.out.mkdir(parents=True, exist_ok=True)
    write_rows(args.out / "cluster_scores.csv", rows)
    summarize(rows, args.out)


if __name__ == "__main__":
    main()
