"""Prospective validation of the previously chosen cheap inquiry rule."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import random
from collections import defaultdict
from dataclasses import asdict, replace
from pathlib import Path
from statistics import fmean

from contracts import HERE, make_contract
from language import Quote, Parser
from reports import percentile_interval, write_csv
from scenarios import render
from simulation import OTHER, Case, Notice
from study import TARIFFS, choose, gzip_write, hash_bytes, one_cpu, run_case, source_lock, write_json

SEEDS = tuple(range(75063500, 75063516))
ARMS = ("cold_rebid", "cold_filter", "always_inquire", "heuristic")
POLICY_SHA = "530f32ef4da5869d038ef8ce8d6ee6030a8732ac2035da5de908bb8635656ffb"
POLICY = HERE / "results" / "policy.json"
ENDPOINTS = ("priced_value", "net_value", "all_messages", "all_bytes", "value_A", "value_B",
             "traffic_A", "traffic_B", "value_less_sent_A", "value_less_sent_B", "holder_loss_A",
             "holder_loss_B", "idle_slots", "rejected_transfers", "budget_blocks", "inquiry",
             "early_stale")


def hidden_pair(seed, index):
    rng = random.Random(f"hidden-prefix/{seed}/{index}")
    owner = rng.choice("AB")
    peer = OTHER[owner]
    latency = rng.randint(1, 3)
    tick = rng.randint(1, 12)
    start = tick + 3 * latency + rng.randint(1, 4)
    starts = tuple(start + i * 5 + rng.randint(0, 1) for i in range(4))
    owners = (owner, owner, rng.choice("AB"), rng.choice("AB"))
    costs = tuple(rng.randrange(0, 16) for _ in starts)
    donor = Quote(tuple(rng.choice((12, 15, 18, 20)) if owns == owner else 0 for owns in owners),
                  0, 4, starts[-1] + 1)
    receiver = Quote(tuple(rng.randint(10, 20) if owns == owner else rng.randint(3, 9)
                           for owns in owners), 0, 0, starts[-1] + 1)
    time = tick + 2 * latency
    permit = Quote(tuple(rng.randrange(5) for _ in starts), rng.randint(1, 4), 0, time + latency)
    prefix = sorted([Notice(0, owner, 0, render(donor, owner, 1), donor),
                     Notice(0, peer, 0, render(receiver, peer, 1), receiver)], key=lambda n: n.user)
    prefix.append(Notice(tick, owner, 0, render(donor, owner, 1), donor))
    hidden = random.Random(f"independent-future/{seed}/{index}").randrange(2)
    case = Case(f"{seed}/hidden/{index:02d}", "hidden", "future", starts, owners,
                costs, latency, 20, tuple(prefix))
    yield 0, hidden, case
    tail = Notice(time, owner, 1, render(permit, owner, 1), permit)
    yield 1, hidden, replace(case, notices=(*case.notices, tail))


def contracts():
    for seed in SEEDS:
        for index in range(24):
            rng = random.Random(f"future-mixture-choice/{seed}/{index}")
            group = rng.choices(("ordinary", "mixed", "short", "costly_stale"),
                                (20, 40, 10, 30))[0]
            case = make_contract(seed, "future", group, index)
            costs = (tuple(cost + rng.randint(1, 6) for cost in case.costs)
                     if rng.random() < 0.5 else case.costs)
            yield -1, -1, replace(case, name=f"{seed}/shifted/{index:02d}",
                                   family="shifted", costs=costs)
        for index in range(16):
            yield from hidden_pair(seed, index)


def lock():
    result = source_lock()
    for name in ("EXTENSION_PLAN.md", "extension.py"):
        result[name] = hash_bytes((HERE / name).read_bytes().replace(b"\r\n", b"\n"))
    if hash_bytes(POLICY.read_bytes()) != POLICY_SHA:
        raise AssertionError("First experiment policy was modified")
    result["original_policy_sha256"] = POLICY_SHA
    return result


def read_contract(row):
    raw = row["case"]
    notices = []
    for n in raw["notices"]:
        q = n["truth"]
        notices.append(Notice(n["tick"], n["user"], n["revision"], n["text"],
                              Quote(tuple(q["values"]), q["max_transfer"], q["keep"], q["expiry"])))
    return Case(raw["name"], raw["family"], raw["split"], tuple(raw["starts"]),
                tuple(raw["initial_owners"]), tuple(raw["costs"]), raw["latency"], raw["cap"],
                tuple(notices))


def freeze(data):
    data.mkdir(parents=True, exist_ok=True)
    header = data / "freeze.json"
    if header.exists():
        raise FileExistsError("Use an empty freeze directory")
    digest_parts = []
    with gzip_write(data / "contracts.jsonl.gz") as stream:
        for branch, draw, case in contracts():
            line = json.dumps(dict(branch=branch, draw=draw, case=asdict(case)),
                              separators=(",", ":")) + "\n"
            stream.write(line)
            digest_parts.append(line)
    write_json(header, dict(sources=lock(), seeds=SEEDS, count=len(digest_parts),
                            contracts_sha256=hash_bytes("".join(digest_parts).encode())))
    print("Frozen prospective futures", len(digest_parts), flush=True)


def with_cost(run, row, budget):
    traffic = 0
    for user in "AB":
        revisions = [e for e in run.trace if e["event"] == "public_revision" and e["user"] == user]
        fee = (row[f"sent_messages_{user}"] + len(revisions)) * budget.message_cost
        fee += (row[f"sent_bytes_{user}"] + sum(e["bytes"] for e in revisions)) * budget.byte_cost
        row[f"traffic_{user}"] = fee
        row[f"value_less_sent_{user}"] = row[f"value_{user}"] - fee
        traffic += fee
    ledger = row["sent_messages_ledger"] * budget.message_cost + row["sent_bytes_ledger"] * budget.byte_cost
    if abs(ledger + traffic - row["full_traffic_cost"]) > 1e-9:
        raise AssertionError("Participant plus ledger traffic must sum to the full charge")
    return row


def summarize(pairs, label, group, draws, source, metrics=ENDPOINTS):
    results = []
    for control in tuple(arm for arm in ARMS if arm != "heuristic"):
        for metric in metrics:
            clusters = defaultdict(list)
            for arms in pairs:
                x, y = arms["heuristic"], arms[control]
                clusters[int(x["seed"])].append(float(x[metric]) - float(y[metric]))
            effects = [effect for cluster in clusters.values() for effect in cluster]
            vals = [fmean(clusters[s]) for s in sorted(clusters)]
            low, high = percentile_interval(vals, draws)
            results.append(dict(source=source, budget=label, population=group, comparator=control,
                                primary=source == "prospective" and control == "cold_rebid"
                                and group in ("shifted", "hidden_draw"),
                                metric=metric, contracts=len(effects), delta=fmean(vals),
                                low95=low, high95=high,
                                positive=sum(effect > 1e-9 for effect in effects),
                                equal=sum(abs(effect) <= 1e-9 for effect in effects),
                                negative=sum(effect < -1e-9 for effect in effects)))
    return results


def bootstrap_draws():
    rng = random.Random(75063711)
    return [rng.choices(range(len(SEEDS)), k=len(SEEDS)) for _ in range(5000)]


def original_exploratory(output, draws):
    paired = defaultdict(dict)
    with gzip.open(HERE / "results" / "test_paired.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            paired[row["budget"], row["stratum"], row["case"]][row["arm"]] = row
    groups = defaultdict(list)
    for (label, stratum, _), arms in paired.items():
        groups[label, stratum].append(arms)
        groups[label, "overall_equal_strata"].append(arms)
    metrics = tuple(metric for metric in ENDPOINTS if "traffic" not in metric and "less_sent" not in metric)
    rows = [row for (label, group), pairs in groups.items()
            for row in summarize(pairs, label, group, draws, "original_exploratory", metrics)]
    write_csv(output / "exploratory_original.csv", rows)


def evaluate(data, output):
    manifest = json.loads((data / "freeze.json").read_text(encoding="utf-8"))
    raw = gzip.decompress((data / "contracts.jsonl.gz").read_bytes())
    if manifest["sources"] != lock() or manifest["contracts_sha256"] != hash_bytes(raw):
        raise AssertionError("Prospective implementation or data changed")
    records = [json.loads(line) for line in raw.splitlines()]
    if len(records) != manifest["count"]:
        raise AssertionError("Prospective count differs from the manifest")
    fit = json.loads(POLICY.read_text(encoding="utf-8"))["fit"]
    parser = Parser()
    output.mkdir(parents=True, exist_ok=True)
    draws = bootstrap_draws()
    reports, sensitivity, means = [], [], []
    with gzip_write(output / "future_paired.csv.gz") as stream:
        writer = None
        for label, budget in TARIFFS.items():
            paired = defaultdict(list)
            prefixes = {}
            for item in records:
                case = read_contract(item)
                branch, draw = item["branch"], item["draw"]
                rows, runs = {}, {}
                for arm in ARMS:
                    run, row = run_case(case, arm, parser, budget, choose(arm, fit[label]))
                    scores = with_cost(run, row, budget)
                    rows[arm] = dict(case=case.name, seed=int(case.name.split("/")[0]), group=case.family,
                                     branch=branch, heldout_draw=draw, budget=label, arm=arm, **scores)
                    runs[arm] = run
                    if writer is None:
                        writer = csv.DictWriter(stream, list(rows[arm]), lineterminator="\n")
                        writer.writeheader()
                    writer.writerow(rows[arm])
                if branch == -1:
                    paired["shifted"].append(rows)
                    continue
                keys = tuple(tuple((e["tick"], e["event"], json.dumps(e, sort_keys=True))
                                   for e in runs[arm].trace if e["tick"] <= runs[arm].opportunity.tick)
                             for arm in ARMS)
                if branch == 0:
                    prefixes[case.name] = keys
                elif prefixes.pop(case.name) != keys:
                    raise AssertionError("Paired hidden futures differ before the same opportunity")
                paired[["hidden_unchanged", "hidden_short"][branch]].append(rows)
                if branch == draw:
                    paired["hidden_draw"].append(rows)
            if prefixes:
                raise AssertionError("Incomplete matched pairs")
            for group, population in paired.items():
                reports.extend(summarize(population, label, group, draws, "prospective"))
                for arm in ARMS:
                    means.append(dict(budget=label, population=group, arm=arm, contracts=len(population),
                                      **{k: fmean(arms[arm][k] for arms in population)
                                         for k in ENDPOINTS}))
            control = "cold_rebid"
            for weight in (0, 0.01, 0.1, 0.25, 0.50, 0.75, 1):
                clusters = defaultdict(list)
                for control_future, short_future in zip(paired["hidden_unchanged"], paired["hidden_short"]):
                    if control_future[control]["case"] != short_future[control]["case"]:
                        raise AssertionError("Reweighting requires matched prefixes")
                    a = control_future["heuristic"]["priced_value"] - control_future[control]["priced_value"]
                    b = short_future["heuristic"]["priced_value"] - short_future[control]["priced_value"]
                    clusters[short_future[control]["seed"]].append((1 - weight) * a + weight * b)
                vals = [fmean(clusters[s]) for s in sorted(clusters)]
                low, high = percentile_interval(vals, draws)
                sensitivity.append(dict(budget=label, hidden_short_probability=weight,
                                        delta=fmean(vals), low95=low, high95=high))
            print("Prospective", label, len(records), "futures", flush=True)
    write_csv(output / "prospective_intervals.csv", reports)
    write_csv(output / "prospective_means.csv", means)
    write_csv(output / "prospective_base_rates.csv", sensitivity)
    original_exploratory(output, draws)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("freeze", "evaluate"))
    cli.add_argument("--data", type=Path, default=HERE / "data_future")
    cli.add_argument("--out", type=Path, default=HERE / "results_future")
    args = cli.parse_args()
    print("Logical CPU", one_cpu(), flush=True)
    if args.mode == "freeze":
        freeze(args.data)
    else:
        evaluate(args.data, args.out)
