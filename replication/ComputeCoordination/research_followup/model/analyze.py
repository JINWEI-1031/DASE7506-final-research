"""Replay archived tariff decisions and ablate the expected-utility rule (Python 3.11+)."""

import argparse
from collections import defaultdict
import csv
import importlib.util
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import mean


HERE = Path(__file__).resolve().parent
STUDY = HERE.parents[1] / "depth_study" / "model_information"
PRICES = (0.10, 0.55, 1.40)
MODELS = ("deepseek", "qwen")
MODES = tuple(product(("joint", "product"), ("role", "push"), ("actual", "middle")))
FULL = ("joint", "role", "actual")
SEED = 75065523


def load_audited():
    path = STUDY / "qwen" / "independent_check.py"
    spec = importlib.util.spec_from_file_location("provider_audit", path)
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    cases, actions, prices, _ = audit.load("cost_transfer", STUDY / "qwen" / "raw")
    return cases, actions, prices, audit.net


def rescue_probability(case, distribution):
    s = case["snapshot"]
    assert not s["receiver_has_current_quote"] and s["gross_value"] > s["exercise_cost"]
    counts = case["counts"]
    total = sum(counts)
    joint = [x / total for x in counts]
    if distribution == "product":
        delay = [sum(joint[:2]), sum(joint[2:])]
        authorization = [sum(joint[::2]), sum(joint[1::2])]
        joint = [d * a for d, a in product(delay, authorization)]
    rescue = 0
    for weight, (arrive, (start, deadline, notice)) in zip(joint, product(case["delays"], case["authorization"])):
        def completes(quote):
            return max(quote, start, notice) + s["work_ticks"] <= min(deadline, s["horizon"])

        fallback = s["fallback_arrival"]
        rescue += weight * (completes(min(fallback, arrive)) - completes(fallback))
    return rescue


def margins(case, mode):
    distribution, accounting, tariff = mode
    rescue = rescue_probability(case, distribution)
    s = case["snapshot"]
    gross_surplus = s["gross_value"] - s["exercise_cost"]
    packets, wire_bytes = (2, 160) if accounting == "role" and case["seat"] == "receiver" else (1, 120)
    values = []
    for actual_price in PRICES:
        price = actual_price if tariff == "actual" else 0.55
        values.append(rescue * (gross_surplus - price - .064) - packets * price - .001 * wire_bytes)
    return values


def regret(picks, true_margins):
    return mean(max(0, margin) - action * margin for action, margin in zip(picks, true_margins))


def row_for(case, actions, prices, audited_net):
    true = margins(case, FULL)
    assert true[0] > true[1] > true[2]
    early = "ask" if case["seat"] == "receiver" else "push"
    label = case["case"]
    keys = [f"{label}-{i}" for i in range(3)]
    assert tuple(prices[key] for key in keys) == PRICES
    for price, reconstructed in zip(PRICES, true):
        benchmark = audited_net(case, case["counts"], price)
        assert abs(benchmark[early] - benchmark["wait"] - reconstructed) < 1e-10
    optimum = [v > 0 for v in true]
    k_opt = sum(optimum)
    entry = {"case": label, "seat": case["seat"], "profile": case["profile"],
             "optimum": bits(optimum), "margin_low": true[0], "margin_mid": true[1], "margin_high": true[2]}
    for model in MODELS:
        picks = [actions[model][key] == early for key in keys]
        k = sum(picks)
        repaired = [i < k for i in range(3)]
        raw_loss, residual = regret(picks, true), regret(repaired, true)
        recovered = raw_loss - residual
        assert recovered >= -1e-9
        entries = {"sequence": bits(picks), "raw_loss": raw_loss, "order_loss": recovered,
                   "excess_loss": residual if k > k_opt else 0.,
                   "shortfall_loss": residual if k < k_opt else 0.,
                   "wrong_order": picks != repaired, "too_many": k > k_opt, "too_few": k < k_opt,
                   "right_count": k == k_opt, "exact_raw": picks == optimum, "exact_sorted": repaired == optimum}
        assert abs(raw_loss - recovered - entries["excess_loss"] - entries["shortfall_loss"]) < 1e-10
        entry.update({f"{model}_{field}": value for field, value in entries.items()})
    for mode in MODES:
        name = "_".join(mode)
        picks = [m > 0 for m in margins(case, mode)]
        entry[f"{name}_loss"] = regret(picks, true)
        entry[f"{name}_correct"] = sum(a == b for a, b in zip(picks, optimum))
        entry[f"{name}_exact"] = picks == optimum
    assert entry["joint_role_actual_loss"] == 0
    entry["interaction_loss"] = (entry["product_push_actual_loss"] - entry["product_role_actual_loss"]
                                 - entry["joint_push_actual_loss"] + entry["joint_role_actual_loss"])
    return entry


def bits(values):
    return "".join("E" if flag else "W" for flag in values)


def bootstrap(rows):
    strata = defaultdict(list)
    for i, r in enumerate(rows):
        strata[r["seat"], r["profile"]].append(i)
    assert all(len(group) == 3 for group in strata.values())
    rng = Random(SEED)
    return [[rng.choice(group) for group in strata.values() for _ in group] for _ in range(4000)]


def estimate(rows, field, draws):
    values = [r[field] for r in rows]
    n = len(values)
    samples = sorted(sum(values[i] for i in draw) / n for draw in draws)
    def quantile(p):
        pos = p * (len(samples) - 1)
        lo = int(pos)
        return samples[lo] + (pos - lo) * (samples[lo + 1] - samples[lo])
    return {"mean": mean(values), "ci95": [quantile(.025), quantile(.975)]}


def summarize(rows):
    draws = bootstrap(rows)
    models = {}
    for model in MODELS:
        m = {field: estimate(rows, f"{model}_{field}", draws)
             for field in ("raw_loss", "order_loss", "excess_loss", "shortfall_loss")}
        for field in ("wrong_order", "too_many", "too_few", "right_count", "exact_raw", "exact_sorted"):
            m[field] = sum(row[f"{model}_{field}"] for row in rows)
        models[model] = m
    rules = {}
    for mode in MODES:
        name = "_".join(mode)
        rules[name] = {"regret": estimate(rows, f"{name}_loss", draws),
                       "correct": sum(r[f"{name}_correct"] for r in rows),
                       "exact_sequences": sum(r[f"{name}_exact"] for r in rows)}
    return {"templates": len(rows), "models": models, "rules": rules,
            "dependence_by_cost_interaction": estimate(rows, "interaction_loss", draws)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args()
    cases, actions, prices, audited_net = load_audited()
    rows = [row_for(case, actions, prices, audited_net) for case in cases]
    assert len(rows) == 24
    groups = {"all": rows, "crossover": [r for r in rows if "cross" in r["profile"]],
              "constant_optimum": [r for r in rows if "always" in r["profile"]]}
    summary = {name: summarize(group) for name, group in groups.items()}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    with (args.out / "templates.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print("Verified 72 true margins, 144 archived decisions and 24 per-template loss identities per provider.")


if __name__ == "__main__":
    main()
