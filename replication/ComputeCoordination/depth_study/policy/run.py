"""Freeze, fit, and evaluate the site-dependent quote policy on disjoint clusters."""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import mean
import math
import os

for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ[name] = "1"

from simulation import (ARCHIVE, PRIMARY, PRICES, SPLITS, WORLDS, compatible_indices, difference,
                        outcomes, scenarios, utility, witness, world_distribution)
from policies import (COMPARATORS, MARGINALS, PUBLIC, expected, fit, logloss, predict)

ROOT = Path(__file__).resolve().parent
SOURCES = {name: ROOT / name for name in ("PLAN.md", "simulation.py", "policies.py", "run.py")}
SOURCES.update({f"deepseek_experiment/{name}": ARCHIVE / name
                for name in ("study.py", "simulator.py", "evaluate.py")})
BOOTSTRAP_SEED = 75113901
BOOTSTRAP_DRAWS = 4000
POLICIES = (*PUBLIC, "true_distribution", "hindsight")
METRICS = ("utility", "commit", "packets", "bytes", "gross", "exercise", "action")


def write_json(path, data):
    path.write_bytes((json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode())


def append_line(handle, data):
    handle.write(json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n")


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def freeze():
    assert all(not set(a).intersection(b) for name, a in SPLITS.items() for other, b in SPLITS.items() if name != other)
    return {"sha256": {key: file_hash(path) for key, path in SOURCES.items()},
            "splits": SPLITS, "bootstrap": {"draws": BOOTSTRAP_DRAWS, "seed": BOOTSTRAP_SEED},
            "worlds": WORLDS, "packet_prices": PRICES}


def verify_design(path):
    manifest = json.loads(path.read_text())
    if manifest["sha256"] != freeze()["sha256"]:
        raise ValueError("Frozen design or referenced archived files changed.")
    return file_hash(path)


def probes(split, directory):
    with (directory / f"{split}_probes.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for scenario in scenarios(split):
            options = scenario.observe("stable")
            _, _, rescue = outcomes(scenario.observation, options)
            mask = compatible_indices(scenario.entries, options)
            assert mask and all(rescue == scenario.bitmap[index] for index in mask)
            append_line(handle, {"case": scenario.case, "cluster": scenario.cluster, "site": scenario.site,
                                 "observation": scenario.observation, "realized_timing": options,
                                 "compatible_cells": mask, "rescue": rescue,
                                 "charge_at_primary": -difference(0, scenario.observation)})
            yield scenario, mask, rescue


def marginal_audit(model):
    result = {}
    tables = {f"{w}:{site}": world_distribution(w, site) for w, site in product(WORLDS, (0, 1))}
    tables.update(pooled=model["pooled"], **{f"fitted:{site}": p for site, p in model["joint"].items()})
    for key, p in tables.items():
        deviation = max(abs(sum(p[i] for i in group) - 1 / len(groups))
                        for groups in MARGINALS for group in groups)
        assert deviation < 1e-9
        result[key] = deviation
    return result


def fit_historical(path, digest):
    training, validation = (list(probes(split, path)) for split in ("train", "validation"))
    model, tuning = fit(training, validation)
    charge = math.fsum(-difference(0, s.observation) for s, _, _ in (*training, *validation))
    extra_commit_charge = sum(rescue for _, _, rescue in (*training, *validation)) * (PRIMARY + .064)
    persist = {"design_sha256": digest, "model": model, "selection": tuning,
               "marginal_max_error": marginal_audit(model),
               "n_train": len(training), "n_validation": len(validation),
               "diagnostic_transfer_charge": charge, "observed_incremental_commit_charge": extra_commit_charge}
    write_json(path / "frozen_fit.json", persist)


def test_rows(model, output):
    grouped = defaultdict(list)
    with (output / "test_pairs.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for scenario in scenarios("test"):
            obs = scenario.observation
            picks, probs, weights, bounds = predict(model, scenario.site, obs, scenario.entries, scenario.bitmap, scenario.point)
            for world in WORLDS:
                options = scenario.observe(world)
                wait, early, rescue = outcomes(obs, options)
                mask = compatible_indices(scenario.entries, options)
                assert mask and all(scenario.bitmap[i] == rescue for i in mask)
                true_weights = world_distribution(world, scenario.site)
                true_p = expected(scenario.bitmap, true_weights)
                true_delta = difference(true_p, obs)
                actions = {**picks, "true_distribution": true_delta > 1e-12,
                           "hindsight": difference(rescue, obs) > 1e-12}
                category = "wait" if bounds[1] <= 1e-12 else "early" if bounds[0] >= -1e-12 else "ambiguous"
                for policy in ("joint", "independent", "pooled", "true_distribution", "minimax", "no_auth_dependence", "no_revision_dependence"):
                    assert category == "ambiguous" or actions[policy] == (category == "early") or (
                        category == "early" and abs(bounds[0]) < 1e-12)
                assert bounds[0] - 1e-9 <= true_delta <= bounds[1] + 1e-9
                row = {"case": scenario.case, "cluster": scenario.cluster, "world": world,
                       "site": scenario.site, "transport": scenario.transport, "profile": scenario.profile,
                       "observation": obs, "realized_timing": options, "rescue_bitmap": scenario.bitmap,
                       "rescue": rescue, "probability": {**probs, "true_distribution": true_p},
                       "joint_logloss": {k: logloss(v, mask) for k, v in {**weights, "true_distribution": true_weights}.items()},
                       "utility_bounds": bounds, "certificate": category, "act": actions, "arms": [wait, early]}
                append_line(handle, row)
                grouped[world].append(row)
    return grouped


def picks_result(row, policy, price):
    action = (difference(row["rescue"], row["observation"], price) > 1e-12
              if policy == "hindsight" else row["act"][policy])
    out = row["arms"][int(action)]
    return (utility(out, price), int(out["finished"] is not None), out["total_packets"], out["bytes"],
            out["value"], out["exercise"], int(action))


def percentile(values, level):
    at = (len(values) - 1) * level
    lo = int(at)
    return values[lo] + (values[min(lo + 1, len(values) - 1)] - values[lo]) * (at - lo)


def interval(clusters, samples):
    boots = sorted(sum(clusters[i] for i in indices) / len(indices) for indices in samples)
    return [percentile(boots, .025), percentile(boots, .975)]


def outcome_delta(row, challenger="joint", control="independent", price=PRIMARY):
    real = difference(row["rescue"], row["observation"], price)
    return (int(row["act"][challenger]) - int(row["act"][control])) * real


def compare(rows, control, samples):
    utility_clusters, commit_clusters = defaultdict(list), defaultdict(list)
    wins, losses, changed = 0, 0, 0
    for row in rows:
        diff = outcome_delta(row, control=control)
        flip = int(row["act"]["joint"]) - int(row["act"][control])
        utility_clusters[row["cluster"]].append(diff)
        commit_clusters[row["cluster"]].append(flip * row["rescue"])
        wins += diff > 1e-12
        losses += diff < -1e-12
        changed += flip != 0
    ut, commit = ([mean(v) for _, v in sorted(group.items())] for group in (utility_clusters, commit_clusters))
    return {"delta_utility": mean(ut), "ci95_utility": interval(ut, samples),
            "delta_commit": mean(commit), "ci95_commit": interval(commit, samples),
            "wins": wins, "losses": losses, "action_flips": changed}


def calibration(rows):
    result = {}
    for policy in rows[0]["probability"]:
        bins = defaultdict(list)
        errors = []
        for row in rows:
            p = row["probability"][policy]
            y = row["rescue"]
            bins[min(9, int(10 * p))].append((p, y))
            errors.append(difference(p, row["observation"]) - difference(y, row["observation"]))
        groups = {str(i): {"n": len(v), "forecast": mean(p for p, _ in v), "observed": mean(y for _, y in v)}
                  for i, v in sorted(bins.items())}
        result[policy] = {"brier": mean((row["probability"][policy] - row["rescue"]) ** 2 for row in rows),
                          "probability_mean": mean(row["probability"][policy] for row in rows),
                          "observed_rate": mean(row["rescue"] for row in rows),
                          "increment_rmse": math.sqrt(mean(x * x for x in errors)), "bins": groups,
                          "mean_joint_logloss": (mean(row["joint_logloss"][policy] for row in rows)
                                                 if policy in rows[0]["joint_logloss"] else None)}
    return result


def averages(rows, price):
    return {p: {m: mean(values) for m, values in zip(METRICS, zip(*(picks_result(row, p, price) for row in rows)))}
            for p in POLICIES}


def summarize(grouped, fit_info, output):
    rng = Random(BOOTSTRAP_SEED)
    n = len(SPLITS["test"])
    samples = [rng.choices(range(n), k=n) for _ in range(BOOTSTRAP_DRAWS)]
    best = fit_info["selection"]["best_comparator"]
    reports, examples = {}, []
    for world, rows in grouped.items():
        assert len(rows) == n * 48
        comparisons = {other: compare(rows, other, samples) for other in POLICIES if other != "joint"}
        disagree = [row for row in rows if row["act"]["joint"] != row["act"][best]]
        ambiguous = [row for row in rows if row["certificate"] == "ambiguous"]
        groups = {f"site_{site}_{seat}": [row for row in rows if row["site"] == site and row["observation"]["seat"] == seat]
                  for site, seat in product((0, 1), ("owner", "receiver"))}
        reports[world] = {"n": len(rows), "comparisons": comparisons,
                          "site_seat_comparisons": {g: {k: compare(r, k, samples) for k in dict.fromkeys((best, "independent"))}
                                                    for g, r in groups.items()},
                          "certificates": dict(Counter(row["certificate"] for row in rows)),
                          "ambiguous_gaps": {p: mean(outcome_delta(row, control=p) for row in ambiguous)
                                             for p in dict.fromkeys(("minimax", best, "independent"))},
                          "action_flips_outside_ambiguity": {p: sum(row["act"]["joint"] != row["act"][p]
                                                                   for row in rows if row["certificate"] != "ambiguous")
                                                             for p in PUBLIC if p != "joint"},
                          "report_by_price": {str(price): averages(rows, price) for price in PRICES},
                          "calibration": calibration(rows),
                          "disagreement_with_selected_baseline": calibration(disagree) if disagree else None}
        for control in dict.fromkeys((best, "independent", "true_distribution")):
            for direction in (-1, 1):
                row = max(rows, key=lambda r: direction * outcome_delta(r, control=control))
                delta = outcome_delta(row, control=control)
                if direction * delta > 1e-12:
                    traced = outcomes(row["observation"], row["realized_timing"], trace=True)
                    examples.append({**row, "trace": traced[:2], "control": control, "joint_minus_control": delta})
    stable = reports["stable"]["comparisons"][best]
    gain = stable["delta_utility"]
    charge = fit_info["diagnostic_transfer_charge"]
    lower, upper = stable["ci95_utility"]
    horizon = {"eligible_contracts_expected": math.ceil(charge / gain) if gain > 0 else None,
               "implied_ci95_min_contracts": math.ceil(charge / upper) if upper > 0 else None,
               "implied_ci95_max_contracts": math.ceil(charge / lower) if lower > 0 else None,
               "existing_complete_probe_panel_incremental_transfer_cost": 0.,
               "incremental_commit_charge_is_in_realized_delta": True}
    report = {"best_validation_comparator": best, "worlds": reports, "diagnostic_amortization": horizon}
    write_json(output / "summary.json", report)
    write_json(output / "examples.json", examples)
    with (output / "comparisons.csv").open("w", encoding="utf-8", newline="") as handle:
        heading = ("world", "comparator", "mean_delta_utility", "utility_lower", "utility_upper", "mean_delta_commit",
                   "commit_lower", "commit_upper", "wins", "losses", "action_flips")
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(heading)
        for world, report in reports.items():
            for p, c in report["comparisons"].items():
                writer.writerow((world, p, c["delta_utility"], *c["ci95_utility"], c["delta_commit"],
                                 *c["ci95_commit"], c["wins"], c["losses"], c["action_flips"]))
    print(f"Validation selected {best}. Stable test advantage {gain:.6f} (95% {lower:.6f}, {upper:.6f}).")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("freeze", "witness", "fit", "test"))
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    manifest = ROOT / "freeze.json"
    if args.stage == "freeze":
        if manifest.exists():
            raise SystemExit("Frozen manifest already exists.")
        write_json(manifest, freeze())
        return
    args.out.mkdir(parents=True, exist_ok=True)
    if args.stage == "witness":
        write_json(args.out / "witness.json", witness())
        return
    digest = verify_design(manifest)
    if args.stage == "fit":
        fit_historical(args.out, digest)
        return
    fit_info = json.loads((args.out / "frozen_fit.json").read_text())
    if fit_info["design_sha256"] != digest:
        raise SystemExit("Historical fit does not match this frozen design.")
    model = fit_info["model"]
    model["joint"] = {int(site): p for site, p in model["joint"].items()}
    summarize(test_rows(model, args.out), fit_info, args.out)
    write_json(args.out / "manifest.json", {p.name: file_hash(p) for p in sorted(args.out.iterdir())
                                           if p.is_file() and p.name != "manifest.json"})


if __name__ == "__main__":
    main()
