"""Account for failed work and compare dispatch-time feasibility checks."""
import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from random import Random
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "core" / "causal"))
import model
import oracle

CHECKS = ("none", "exact", "short", "long")
PRICES = (0.0, 0.5, 1.0, 2.0)


@dataclass(frozen=True)
class Record:
    finish: int | None
    starts: tuple
    rejected_ticks: int
    gain: int
    packets: int
    wire_bytes: int


def replay(task, action, check):
    """Tick clock independent of the original event-queue implementation."""
    current = 0
    cached = task.primed
    started = {}
    due = defaultdict(list)
    quotes = [(task.fallback, task.fallback + task.fallback_delay)]
    if action != "skip":
        quotes.append((0, task.early_delay if action == "ask" else task.push_delay))
    arrived = defaultdict(list)
    for sent, received in quotes:
        arrived[received].append(int(0 <= task.revision <= sent))
    estimated = {"none": 0, "exact": task.work, "short": max(1, task.work - 1),
                 "long": task.work + 1}[check]
    finish = None
    deadline = min(task.horizon, task.closes)
    # The code tests public deadlines only after the notice. Revisions take
    # effect when observed. No future revision is used in the launch check.
    for tick in range(task.horizon + 1):
        if tick == task.revision:
            current += 1
            cached = False
        if current in arrived.get(tick, ()):
            cached = True
        if (finish is None and task.notice >= 0 and task.notice <= tick
                and cached and current not in started and task.value > task.exercise
                and tick + estimated <= deadline):
            started[current] = tick
            due[tick + task.work].append(current)
        if current in due.get(tick, ()) and tick <= deadline:
            finish = tick
            break
    success = int(finish is not None)
    notices = int(task.opens >= 0) + int(task.revision >= 0)
    packets = 2 + notices + success + {"skip": 0, "ask": 2, "push": 1}[action]
    wire = 160 + 48 * notices + 64 * success + {"skip": 0, "ask": 160, "push": 120}[action]
    # Shared fallback, revision and authorization traffic are unchanged. Each
    # successful commit contributes one 64-byte packet.
    baseline_success = int(oracle.check(task, action)[0] is not None)
    return Record(finish, tuple(started.items()), (len(started) - success) * task.work,
                  success * (task.value - task.exercise), packets - baseline_success + success,
                  wire + 64 * (success - baseline_success))


def check_reference(task, action, row):
    original = model.execute(task, action, trace=True)
    attempts = tuple((event["version"], event["time"] - task.origin)
                     for event in original["timeline"] if event["event"] == "start")
    assert row.starts == attempts
    assert (row.finish, row.gain, row.packets, row.wire_bytes) == oracle.check(task, action)
    assert (row.finish, row.gain, row.packets, row.wire_bytes) == (
        original["finished"], original["gain"], original["total_packets"], original["bytes"])


def gather(seeds):
    groups = defaultdict(Counter)
    with patch.object(model, "SEEDS", seeds):
        for task in model.async_tasks():
            for action in model.ARMS:
                baseline = replay(task, action, "none")
                check_reference(task, action, baseline)
                for check in CHECKS:
                    row = baseline if check == "none" else replay(task, action, check)
                    if check in ("short", "exact"):
                        assert row.finish == baseline.finish
                    if row.finish is not None:
                        assert baseline.finish is not None
                    totals = groups[task.cluster, action, check]
                    totals.update(contracts=1, starts=len(row.starts), commits=int(row.finish is not None),
                                  lost_commits=int(baseline.finish is not None and row.finish is None),
                                  failed_ticks=row.rejected_ticks, gain=row.gain, packets=row.packets,
                                  wire_bytes=row.wire_bytes)
    return groups


def component(row):
    return tuple(row[k] for k in ("gain", "packets", "wire_bytes", "failed_ticks"))


def subtract(a, b):
    return tuple(i-j for i, j in zip(a, b))


def delta(groups, seed, check):
    return subtract(component(groups[seed, "push", check]), component(groups[seed, "skip", check]))


def average_columns(rows, denominator):
    return tuple(sum(values) / denominator for values in zip(*rows))


def interval(samples):
    values = sorted(samples)
    return [values[99], values[3899]]


def priced(values, byte, failed):
    gain, packets, wire, wasted = values
    return gain - 0.35 * packets - byte * wire - failed * wasted


def evaluate(groups, seeds):
    estimates = {}
    vectors = {key: [delta(groups, seed, key) for seed in seeds] for key in CHECKS}
    vectors["exact_minus_none_interaction"] = [
        subtract(a, b) for a, b in zip(vectors["exact"], vectors["none"])]
    rng = Random(76281117)
    n = len(seeds)
    assert all(groups[s, "skip", "none"]["contracts"] == 64 for s in seeds)
    weights = [Counter(rng.choices(range(n), k=n)) for _ in range(4000)]
    for name, rows in vectors.items():
        point = average_columns(rows, n * 64)
        totals = [tuple(sum(rows[i][j]*w for i, w in draw.items()) / (64*n)
                        for j in range(4)) for draw in weights]
        reports = []
        for byte in (0, 0.001):
            for failed in PRICES:
                reports.append({"byte_price": byte, "failed_tick_price": failed,
                                "estimate": priced(point, byte, failed),
                                "interval": interval([priced(row, byte, failed) for row in totals])})
        estimates[name] = reports
    return estimates


def main():
    totals = []
    output = {}
    for label, seeds in (("archive", model.SEEDS), ("fresh", tuple(range(76281001, 76281097)))):
        groups = gather(seeds)
        output[label] = evaluate(groups, seeds)
        for (seed, arm, check), values in sorted(groups.items()):
            totals.append({"sample": label, "seed": seed, "action": arm, "check": check, **values})
    with (HERE / "cluster_totals.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(totals[0]))
        writer.writeheader()
        writer.writerows(totals)
    (HERE / "results.json").write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    for key, rows in output["fresh"].items():
        print(key, rows[2])
    for name in ("archive", "fresh"):
        for arm in ("push", "skip"):
            filtered = [r for r in totals if r["sample"] == name and r["action"] == arm]
            print(name, arm, [(check, sum(r["failed_ticks"] for r in filtered if r["check"] == check),
                               sum(r["commits"] for r in filtered if r["check"] == check))
                              for check in CHECKS])


if __name__ == "__main__":
    main()
