"""Replay an early-quote deadline overlay on the public HPC2N job chronology."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import exp
from pathlib import Path
from random import Random
from tempfile import gettempdir
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
STEP = 300
HORIZON = 900
EARLY_ARRIVAL = 60
LATE_ARRIVAL = 360
HOUR = 3600
WEEK = 7 * 24 * HOUR
PRICES = (20, 5, 10)
PAST_SPLITS = (
    ("fit", "2002-08-02", "2005-01-01"),
    ("selection", "2005-01-01", "2005-07-01"),
    ("holdout", "2005-07-01", "2006-01-01"),
)
WAIT, EARLY, GLOBAL, CALENDAR, LOAD, RECENCY, RATE, FULL = (
    "wait", "early", "global", "calendar", "load", "recency", "rate", "full_history"
)
ALTERNATIVES = (WAIT, EARLY, GLOBAL, CALENDAR, LOAD, RECENCY, RATE)
POLICIES = (*ALTERNATIVES, FULL)


@dataclass(frozen=True)
class Probe:
    week: int
    weekday: int
    hour: int
    occupancy: int
    age: int
    recent_starts: int
    recent_arrivals: int
    gap: int

    @property
    def rescue(self):
        return EARLY_ARRIVAL < self.gap <= LATE_ARRIVAL


def epoch(date):
    return int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())


def normalized_input(raw):
    return raw.replace(b"\r\n", b"\n")


def read_workload(cache, source):
    metadata = json.loads((HERE / "source.json").read_text(encoding="utf-8"))
    digest = metadata["normalized_sha256"]
    if source is not None:
        choices = (source,)
    else:
        cached = cache / metadata["filename"]
        choices = (cached, *metadata["mirror_urls"]) if cached.is_file() else metadata["mirror_urls"]
    errors = []
    for candidate in choices:
        try:
            if isinstance(candidate, Path):
                raw = candidate.read_bytes()
            else:
                with urlopen(candidate, timeout=45) as response:
                    raw = response.read()
            data = normalized_input(raw)
            if sha256(data).hexdigest() != digest:
                raise ValueError("SWF digest mismatch")
            if isinstance(candidate, str):
                cache.mkdir(parents=True, exist_ok=True)
                (cache / metadata["filename"]).write_bytes(data)
            return data, metadata
        except (OSError, ValueError) as exc:
            errors.append(f"{candidate}: {exc}")
    raise RuntimeError("No verified SWF input available. " + " | ".join(errors))


def parse_workload(data):
    headers = {}
    counts = Counter()
    arrivals = []
    starts = Counter()
    allocation_changes = Counter()
    for raw in data.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(b";"):
            key, _, value = line[1:].partition(b":")
            headers[key.strip()] = value.strip()
            continue
        fields = line.split()
        if len(fields) != 18:
            raise ValueError(f"Expected 18 SWF fields at record {counts['records'] + 1}")
        submit, wait, duration, processors = map(int, fields[1:5])
        counts["records"] += 1
        if submit < 0:
            counts["negative_submission"] += 1
            continue
        arrivals.append(submit)
        if wait < 0 or duration < 0 or processors <= 0:
            counts["invalid_execution_fields"] += 1
            continue
        start = submit + wait
        starts[start] += 1
        if duration:
            allocation_changes[start] += processors
            allocation_changes[start + duration] -= processors
        else:
            counts["zero_duration"] += 1

    unix_start = int(headers[b"UnixStartTime"])
    timeline = sorted(starts)
    study_start = epoch(PAST_SPLITS[0][1]) - unix_start
    study_stop = epoch(PAST_SPLITS[-1][2]) - unix_start
    counts["jobs_with_observed_start"] = starts.total()
    counts["unique_start_timestamps"] = len(timeline)
    counts["simultaneous_start_timestamps"] = sum(n > 1 for n in starts.values())
    counts["max_processors_header"] = int(headers[b"MaxProcs"])
    counts["longest_start_gap_seconds_within_study"] = max(
        b - a for a, b in zip(timeline, timeline[1:])
        if study_start <= a and b < study_stop
    )
    counts["unix_start_time"] = unix_start
    return unix_start, sorted(arrivals), timeline, sorted(allocation_changes.items()), dict(counts)


def build_probes(start_epoch, arrivals, starts, changes):
    if arrivals[0] + start_epoch >= epoch(PAST_SPLITS[0][1]) - HOUR:
        raise ValueError("Trace lacks initial history")
    if arrivals[-1] + start_epoch < epoch(PAST_SPLITS[-1][2]):
        raise ValueError("Trace does not cover the final evaluation horizon")
    current_allocation = 0
    next_change = 0
    result = {}
    for label, first, stop in PAST_SPLITS:
        first_stamp = epoch(first)
        split = []
        for timestamp in range(first_stamp, epoch(stop) - HORIZON, STEP):
            t = timestamp - start_epoch
            # Timestamp ties are known at decision time, and the label starts strictly later.
            while next_change < len(changes) and changes[next_change][0] <= t:
                current_allocation += changes[next_change][1]
                next_change += 1
            next_start = bisect_right(starts, t)
            last_start = starts[next_start - 1] if next_start else t - HOUR - 1
            next_arrival = bisect_right(arrivals, t)
            gap = starts[next_start] - t if next_start < len(starts) else HORIZON + 1
            clock = datetime.fromtimestamp(timestamp, timezone.utc)
            split.append(Probe(
                week=(timestamp - first_stamp) // WEEK,
                weekday=clock.weekday(),
                hour=clock.hour,
                occupancy=current_allocation,
                age=t - last_start,
                recent_starts=next_start - bisect_right(starts, t - HOUR),
                recent_arrivals=next_arrival - bisect_right(arrivals, t - HOUR),
                gap=min(gap, HORIZON + 1),
            ))
        result[label] = split
    return result


def keys(probe):
    period = (probe.weekday >= 5, probe.hour // 8)
    clock = (probe.weekday, probe.hour)
    age = bisect_left((60, 300, 900, HOUR), probe.age)
    load = bisect_right((60, 120, 180, 220), probe.occupancy)
    start_count = bisect_right((2, 6, 12, 24), probe.recent_starts)
    arrivals = bisect_right((2, 6, 12, 24), probe.recent_arrivals)
    return (
        (), period, clock, (*clock, load), (*clock, age),
        (*clock, age, start_count), (*clock, age, start_count, load, arrivals),
    )


def fit(probes):
    counts = [defaultdict(lambda: [0, 0]) for _ in range(7)]
    for probe in probes:
        for table, key in zip(counts, keys(probe)):
            tally = table[key]
            tally[0] += probe.rescue
            tally[1] += 1
    return counts


def predict(model, probe):
    empirical = []
    parents = (None, 0, 1, 2, 2, 4, 5)
    for i, (table, key) in enumerate(zip(model, keys(probe))):
        wins, count = table.get(key, (0, 0))
        parent = parents[i]
        probability = wins / count if parent is None else (wins + 40 * empirical[parent]) / (count + 40)
        empirical.append(probability)
    rate = (probe.recent_starts + 1) / (2 * HOUR)
    return (
        empirical[0], empirical[2], empirical[3], empirical[4],
        exp(-rate * EARLY_ARRIVAL) - exp(-rate * LATE_ARRIVAL), empirical[6],
    )


def score(probes, forecasts, price):
    counts = [[0, 0, 0.0] for _ in POLICIES]
    block_sums = [defaultdict(int) for _ in POLICIES]
    week_sizes = Counter()
    for probe, probabilities in zip(probes, forecasts):
        rescue = probe.rescue
        week_sizes[probe.week] += 1
        for i, probability in enumerate((0.0, 1.0, *probabilities)):
            tally = counts[i]
            tally[2] += (probability - rescue) ** 2
            if probability > price / 100:
                tally[0] += 1
                tally[1] += rescue
                block_sums[i][probe.week] += 100 * rescue - price
    size = len(probes)
    return {
        name: {
            "probes": size,
            "act_early_count": sent,
            "rescue_count": rescued,
            "act_early_fraction": sent / size,
            "rescue_fraction": rescued / size,
            "rescue_given_early": rescued / sent if sent else None,
            "priced_payoff_per_probe": (100 * rescued - price * sent) / (100 * size),
            "brier_loss": brier / size if name not in (WAIT, EARLY) else None,
        }
        for name, (sent, rescued, brier) in zip(POLICIES, counts)
    }, dict(zip(POLICIES, block_sums)), week_sizes


def paired_difference(counts, blocks, weeks, baseline, interval):
    delta = counts[FULL]["priced_payoff_per_probe"] - counts[baseline]["priced_payoff_per_probe"]
    result = {"versus": baseline, "difference_per_probe": delta, "holdout_weeks": len(weeks)}
    if interval:
        week_stats = [
            (blocks[FULL][week] - blocks[baseline][week], size)
            for week, size in sorted(weeks.items())
        ]
        generator = Random(75061201)
        differences = []
        for _ in range(4000):
            chosen = generator.choices(week_stats, k=len(week_stats))
            differences.append(sum(x[0] for x in chosen) / (100 * sum(x[1] for x in chosen)))
        differences.sort()
        result["paired_week_bootstrap_95"] = [differences[100], differences[3899]]
    return result


def shuffle_within_calendar(probes, generator):
    buckets = defaultdict(list)
    for probe in probes:
        buckets[(probe.weekday, probe.hour)].append(probe.gap)
    for gaps in buckets.values():
        generator.shuffle(gaps)
    return [replace(probe, gap=buckets[(probe.weekday, probe.hour)].pop()) for probe in probes]


def evaluate(splits, interval):
    model = fit(splits["fit"])
    forecasts = {
        label: [predict(model, probe) for probe in splits[label]] for label in ("selection", "holdout")
    }
    results = {}
    for price in PRICES:
        dev, _, _ = score(splits["selection"], forecasts["selection"], price)
        baseline = max(ALTERNATIVES, key=lambda name: dev[name]["priced_payoff_per_probe"])
        counts, blocks, weeks = score(splits["holdout"], forecasts["holdout"], price)
        results[str(price)] = {
            "selection": dev,
            "holdout": counts,
            "full_history_contrast": paired_difference(counts, blocks, weeks, baseline, interval),
        }
    return results, forecasts["holdout"]


def describe(probes):
    return {
        "probes": len(probes),
        "weeks": 1 + probes[-1].week,
        "rescue_window_probes": sum(p.rescue for p in probes),
        "no_start_within_15_minutes": sum(p.gap > HORIZON for p in probes),
        "median_allocated_processors": sorted(p.occupancy for p in probes)[len(probes) // 2],
        "max_allocated_processors": max(p.occupancy for p in probes),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(gettempdir()) / "compute_coordination_hpc2n")
    parser.add_argument("--workload", type=Path, help="Verify and use a local copy of the pinned SWF")
    parser.add_argument("--out", type=Path, default=HERE / "results.json")
    args = parser.parse_args()
    data, metadata = read_workload(args.cache, args.workload)
    start_epoch, arrivals, starts, changes, diagnostics = parse_workload(data)
    if diagnostics["records"] != metadata["records_expected"]:
        raise ValueError("Record count differs from the archive's published original minus removed counts")
    probes = build_probes(start_epoch, arrivals, starts, changes)
    real_results, original_predictions = evaluate(probes, interval=True)

    generator = Random(75061202)
    shuffled = {label: shuffle_within_calendar(rows, generator) for label, rows in probes.items()}
    shuffle_results, _ = evaluate(shuffled, interval=False)
    fixed_on_shuffle = {}
    for price in PRICES:
        key = str(price)
        baseline = real_results[key]["full_history_contrast"]["versus"]
        counts, blocks, weeks = score(shuffled["holdout"], original_predictions, price)
        fixed_on_shuffle[key] = {
            "holdout": counts,
            "full_history_contrast": paired_difference(counts, blocks, weeks, baseline, False),
        }

    result = {
        "trace": metadata,
        "plan_sha256": sha256(normalized_input((HERE / "PLAN.md").read_bytes())).hexdigest(),
        "trace_diagnostics": diagnostics,
        "splits": {
            name: {"utc_start": first, "utc_end_exclusive": stop, **describe(probes[name])}
            for name, first, stop in PAST_SPLITS
        },
        "price_unit": "hypothetical hundredths of normalized rescue benefit per early quote",
        "primary_price": PRICES[0],
        "real_order": real_results,
        "calendar_stratified_shuffle_refit": shuffle_results,
        "calendar_stratified_shuffle_fixed_actions": fixed_on_shuffle,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
