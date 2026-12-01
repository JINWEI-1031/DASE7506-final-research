"""Paired seed-level intervals and tariff sensitivity for frozen actions."""
from __future__ import annotations

import csv
import random
from collections import defaultdict
from pathlib import Path
from statistics import fmean

METRICS = ("priced_value", "net_value", "all_messages", "all_bytes", "full_traffic_cost",
           "value_A", "value_B", "sent_messages_A", "sent_messages_B", "sent_bytes_A",
           "sent_bytes_B", "idle_slots", "rejected_transfers", "budget_blocks",
           "stale_rounds", "early_stale", "inquiry", "early_requests", "early_replies")


def write_csv(path: Path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows):
    return {metric: fmean(row[metric] for row in rows) for metric in METRICS}


def percentile_interval(cluster_means, draws):
    replicates = sorted(fmean(cluster_means[i] for i in sample) for sample in draws)
    return replicates[124], replicates[4874]


def contrasts(pairs, draws, label, stratum, comparator):
    results = []
    fixed_arms = sorted(set(pairs[0]) - {"selective"})
    for fixed in fixed_arms:
        for metric in METRICS:
            by_seed = defaultdict(list)
            items = []
            for arms in pairs:
                x, y = arms["selective"], arms[fixed]
                delta = x[metric] - y[metric]
                by_seed[x["seed"]].append(delta)
                items.append(delta)
            seed_means = [fmean(by_seed[s]) for s in sorted(by_seed)]
            low, high = percentile_interval(seed_means, draws)
            results.append(dict(budget=label, stratum=stratum, arm="selective",
                                comparator=fixed, selected_on_dev=fixed == comparator,
                                metric=metric, contracts=len(items), seed_clusters=len(by_seed),
                                delta=fmean(seed_means), low95=low, high95=high,
                                positive=sum(x > 1e-9 for x in items),
                                equal=sum(abs(x) <= 1e-9 for x in items),
                                negative=sum(x < -1e-9 for x in items),
                                minimum=min(items), maximum=max(items)))
    return results


def sensitivity(label, grouped_pairs, comparator):
    by_group = {}
    for stratum, pairs in grouped_pairs.items():
        by_group[stratum] = (
            fmean(a["selective"]["net_value"] - a[comparator]["net_value"] for a in pairs),
            fmean(a["selective"]["full_traffic_cost"] - a[comparator]["full_traffic_cost"]
                  for a in pairs),
        )
    results = []
    short_task, short_fee = by_group["short"]
    other_task = fmean(task for group, (task, _) in by_group.items() if group != "short")
    other_fee = fmean(fee for group, (_, fee) in by_group.items() if group != "short")
    for weight in (0, 0.01, 0.05, 0.10, 0.25, 0.50, 0.75, 1):
        tasks = weight * short_task + (1 - weight) * other_task
        fees = weight * short_fee + (1 - weight) * other_fee
        for multiplier in (0, 0.5, 1, 2, 4, 8):
            results.append(dict(budget=label, comparator=comparator, short_stratum_weight=weight,
                                joint_price_multiplier=multiplier, task_delta=tasks,
                                traffic_fee_delta=fees * multiplier,
                                priced_delta=tasks - fees * multiplier))
    return results


def inquiry_opportunities(pairs, label, stratum):
    actual = [arms for arms in pairs if arms["cold_filter"]["tick"] != ""]
    rows = []
    for arm in ("cold_filter", "always_inquire", "heuristic", "selective"):
        for action in (False, True):
            chosen = [p for p in actual if bool(p[arm]["inquiry"]) == action]
            warm_effect = [p["always_inquire"]["priced_value"] - p["cold_filter"]["priced_value"]
                           for p in chosen]
            rows.append(dict(budget=label, stratum=stratum, arm=arm, choice=int(action),
                             contracts=len(pairs), opportunities=len(actual), matching_choice=len(chosen),
                             inquiry_helped=sum(n > 1e-9 for n in warm_effect),
                             inquiry_equal=sum(abs(n) <= 1e-9 for n in warm_effect),
                             inquiry_hurt=sum(n < -1e-9 for n in warm_effect),
                             always_inquire_priced_delta=fmean(warm_effect) if warm_effect else "",
                             early_stale=sum(p[arm]["early_stale"] for p in chosen)))
    return rows


def report(output, rows, choices):
    cases = defaultdict(dict)
    for row in rows:
        cases[row["budget"], row["stratum"], row["case"]][row["arm"]] = row
    seeds = sorted({row["seed"] for row in rows})
    size = len(seeds)
    rng = random.Random(75063711)
    draws = [rng.choices(range(size), k=size) for _ in range(5000)]
    grouped = defaultdict(lambda: defaultdict(list))
    for (budget, stratum, _), paired in cases.items():
        grouped[budget][stratum].append(paired)
    means, comparisons, prices, opportunities = [], [], [], []
    for budget, groups in grouped.items():
        comparator = choices[budget]["arm"]
        prices.extend(sensitivity(budget, groups, comparator))
        overall = [pair for pairs in groups.values() for pair in pairs]
        for group, pairs in (*groups.items(), ("overall_equal_strata", overall)):
            for arm in pairs[0]:
                arm_rows = [pair[arm] for pair in pairs]
                means.append(dict(budget=budget, stratum=group, arm=arm, contracts=len(arm_rows),
                                  **summarize(arm_rows)))
            comparisons.extend(contrasts(pairs, draws, budget, group, comparator))
            opportunities.extend(inquiry_opportunities(pairs, budget, group))
    write_csv(output / "means.csv", means)
    write_csv(output / "paired_intervals.csv", comparisons)
    write_csv(output / "sensitivity.csv", prices)
    write_csv(output / "opportunities.csv", opportunities)
