"""Retrospective quote certificate reanalysis of both archived DeepSeek captures."""

import argparse
from collections import Counter, defaultdict
import csv
from itertools import product
import json
import math
import os
from pathlib import Path
from random import Random
from statistics import mean
import sys

for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ[name] = "1"

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT.parents[1] / "deepseek_experiment"
sys.path.insert(0, str(ROOT.parent / "policy"))
from policies import ambiguity
from simulation import PRIMARY, difference, forecast, outcomes
from evaluate import quantile, utility, validate_capture
from study import ARMS, BOOTSTRAP_DRAWS, BOOTSTRAP_SEED, verify

EPS = 1e-9
FILTERS = ("shortcut", "support", "marginal")
POLICIES = ("raw", *FILTERS, "independent", "wait")


def route(lower, upper):
    if upper < -EPS:
        return "wait"
    if lower > EPS:
        return "early"
    return "undecided"


def query(case, request):
    obs = case["observation"]
    inputs = forecast(obs)
    bitmap = tuple(outcomes(obs, options)[2] for options in product(*inputs))
    deltas = [difference(bit, obs) for bit in bitmap]
    expected = mean(deltas)
    support = min(deltas), max(deltas)
    lower, upper = sorted(difference(p, obs) for p in ambiguity(bitmap))
    assert support[0] <= lower + EPS and support[1] >= upper - EPS
    assert lower - EPS <= expected <= upper + EPS
    shortcut = obs["receiver_has_current_quote"] or obs["gross_value"] <= obs["exercise_cost"]
    if shortcut:
        assert support[1] < -EPS
    routing = {"shortcut": "wait" if shortcut else "undecided", "support": route(*support),
               "marginal": route(lower, upper)}
    early = ARMS[case["seat"]]
    row = {"case": case["case"], "seat": case["seat"], "transport": case["transport"],
           "profile": case["contract"], "support_lower": support[0], "support_upper": support[1],
           "marginal_lower": lower, "marginal_upper": upper,
           "independent_increment": expected, **{f"{k}_route": v for k, v in routing.items()}}
    realized = case["realization"]
    opens = realized["opens"]
    realized_tuple = (realized["fallback_delay"], realized["early_delay" if early == "ask" else "push_delay"],
                      [opens, realized["closes"], realized["notice"]] if opens >= 0 else None,
                      None if realized["revision"] == -1 else realized["revision"])
    wait_result, early_result, rescue = outcomes(obs, realized_tuple)
    results = {"wait": wait_result, early: early_result}
    row["rescue"] = rescue
    row["realized_increment"] = utility(early_result, PRIMARY) - utility(wait_result, PRIMARY)
    for batch, dirname in (("primary", "raw"), ("repeat", "repeat_raw")):
        captured = validate_capture(ARCHIVE / dirname, request)
        raw = captured["action"]
        row[f"{batch}_provider_tokens"] = captured["usage"]["total_tokens"]
        actions = {"raw": raw, "wait": "wait", "independent": early if expected > EPS else "wait"}
        actions.update({key: raw if value == "undecided" else early if value == "early" else "wait"
                        for key, value in routing.items()})
        for key, action in actions.items():
            row[f"{batch}_{key}_action"] = action
            row[f"{batch}_{key}_utility"] = utility(results[action], PRIMARY)
            row[f"{batch}_{key}_commit"] = int(results[action]["finished"] is not None)
            row[f"{batch}_{key}_independent_regret"] = abs(expected) if action != actions["independent"] else 0.
    return row


def paired(values, resamples):
    boot = sorted(sum(values[i] for i in draw) / len(values) for draw in resamples)
    return {"mean": mean(values), "ci95": [quantile(boot, .025), quantile(boot, .975)]}


def summarize(rows):
    strata = defaultdict(list)
    for i, row in enumerate(rows):
        strata[row["seat"], row["transport"], row["profile"]].append(i)
    rng = Random(BOOTSTRAP_SEED)
    resamples = [tuple(rng.choice(choices) for choices in strata.values() for _ in choices)
                 for _ in range(BOOTSTRAP_DRAWS)]
    n = len(rows)
    result = {"n": n, "routing": {policy: dict(Counter(row[f"{policy}_route"] for row in rows)) for policy in FILTERS}}
    for batch in ("primary", "repeat"):
        scores, comparisons = {}, {}
        raw_tokens = sum(row[f"{batch}_provider_tokens"] for row in rows)
        for policy in POLICIES:
            stem = f"{batch}_{policy}"
            overrides = sum(row[f"{stem}_action"] != row[f"{batch}_raw_action"] for row in rows)
            scores[policy] = {m: mean(row[f"{stem}_{m}"] for row in rows)
                              for m in ("utility", "commit", "independent_regret")}
            scores[policy]["different_actions_vs_raw"] = overrides
            if policy in FILTERS:
                bypassed = [row for row in rows if row[f"{policy}_route"] != "undecided"]
                scores[policy]["hypothetical_calls_avoided"] = len(bypassed)
                scores[policy]["hypothetical_tokens_avoided"] = sum(row[f"{batch}_provider_tokens"] for row in bypassed)
        for treatment, control in ((*((p, "raw") for p in POLICIES if p != "raw"),
                                    ("marginal", "support"), ("marginal", "shortcut"),
                                    ("marginal", "independent"))):
            results = {}
            for metric in ("utility", "commit", "independent_regret"):
                sign = -1 if metric == "independent_regret" else 1
                differences = [sign * (row[f"{batch}_{treatment}_{metric}"] - row[f"{batch}_{control}_{metric}"]) for row in rows]
                results[metric if sign > 0 else "independent_expected_utility"] = paired(differences, resamples)
            comparisons[f"{treatment}_vs_{control}"] = results
        result[batch] = {"archived_tokens": raw_tokens, "policy_metrics": scores, "comparisons": comparisons}
    result["capture_agreement"] = {p: sum(row[f"primary_{p}_action"] == row[f"repeat_{p}_action"] for row in rows)
                                    for p in POLICIES}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    cases, requests = verify()
    rows = [query(case, request) for case, request in zip(cases, requests)]
    summary = {"pooled": summarize(rows)}
    summary.update({seat: summarize([r for r in rows if r["seat"] == seat]) for seat in ARMS})
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "pairs.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "summary.json").write_bytes((json.dumps(summary, indent=2, sort_keys=True) + "\n").encode())
    print(summary["pooled"]["routing"])


if __name__ == "__main__":
    main()
