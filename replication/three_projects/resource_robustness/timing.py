"""Supplemental, paired CPU-time measurement of the Python controller/simulator."""
from __future__ import annotations

import argparse
import csv
import gc
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

from evaluate import DATA, HERE, POLICIES, checked_cases, one_cpu
from cache_audit import VersionPushRun
from language import Parser
from run import REGIMES


def timed_block(cases, policy, budget, parser, repeats):
    gc.collect()
    start = time.process_time_ns()
    for _ in range(repeats):
        for case in cases:
            engine = VersionPushRun(case, policy, parser, budget)
            engine.run()
    return time.process_time_ns() - start


def main(output):
    cpu = one_cpu()
    cases = checked_cases(DATA)
    batches = defaultdict(list)
    parser = Parser()
    for case in cases:
        seed = int(case.name.split("/")[0])
        batches[seed].append(case)
        for notice in case.notices:
            parser.parse(notice.text, len(case.starts), case.cap)
    output.mkdir(parents=True, exist_ok=True)
    budget = REGIMES["low"]
    for policy in POLICIES:
        timed_block(cases[:48], policy, budget, parser, 1)
    # Each seed has a mirror pair of orders and each measured block repeats three times.
    # GC stays enabled as in the regular engine. Exclude explicit pre-block GC from both arms.
    rows = []
    for i, (seed, batch) in enumerate(batches.items()):
        for block in (0, 1):
            order = POLICIES if (i + block) % 2 == 0 else tuple(reversed(POLICIES))
            for position, policy in enumerate(order):
                cpu_ns = timed_block(batch, policy, budget, parser, 3)
                rows.append(dict(seed=seed, block=block, position=position, policy=policy,
                                 contracts=len(batch)*3, process_cpu_ns=cpu_ns))
    with (output / "timing_blocks.csv").open("w", newline="", encoding="utf-8") as dest:
        writer = csv.DictWriter(dest, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    totals = {policy: sum(r["process_cpu_ns"] for r in rows if r["policy"] == policy) for policy in POLICIES}
    per_seed = []
    for seed in batches:
        t, b = (sum(r["process_cpu_ns"] for r in rows if r["policy"] == p and r["seed"] == seed)
                for p in POLICIES)
        per_seed.append((b-t)/b)
    summary = dict(regime="low", logical_cpu=cpu, mode="Python event simulation; pre-parsed quotes; no scoring",
                   cases_per_policy=sum(r["contracts"] for r in rows if r["policy"] == POLICIES[0]),
                   process_cpu_seconds={p: t/1e9 for p, t in totals.items()},
                   relative_cpu_saving=(totals["local_rebid"]-totals["targeted"])/totals["local_rebid"],
                   seed_saving_range=[min(per_seed), max(per_seed)],
                   seed_less_equal_more=[sum(v>0 for v in per_seed), sum(v==0 for v in per_seed),
                                         sum(v<0 for v in per_seed)],
                   median_seed_saving=statistics.median(per_seed), platform_clock=time.get_clock_info("process_time").implementation)
    (output / "timing_summary.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HERE / "results")
    main(cli.parse_args().out)
