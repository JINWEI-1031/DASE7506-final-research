"""Evaluate the HPC2N timing overlay on the separately collected SDSC SP2 trace."""

import argparse
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys
from tempfile import gettempdir
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from depth_study.trace import study as original


DAY = 24 * original.HOUR
TRANSFER = "hpc2n_full_history"
BASELINES = original.ALTERNATIVES
POLICIES = (*original.POLICIES, TRANSFER)


@dataclass
class Workload:
    unix_start: int
    arrivals: list
    starts: list
    changes: list
    diagnostics: dict


def read_sdsc(cache, source):
    metadata = json.loads((HERE / "source.json").read_text(encoding="utf-8"))
    local = cache / metadata["filename"]
    if source is None and not local.is_file():
        with urlopen(metadata["mirror_urls"][0], timeout=45) as response:
            data = original.normalized_input(response.read())
    else:
        data = original.normalized_input((source or local).read_bytes())
    if sha256(data).hexdigest() != metadata["normalized_sha256"]:
        raise ValueError("Clock trace digest does not match the pinned SDSC mirror")
    if source is None and not local.is_file():
        cache.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
    return data, metadata


def parse_sdsc(data, metadata):
    headers = {}
    counts = Counter()
    arrivals = []
    starts = Counter()
    changes = Counter()
    for row in data.splitlines():
        if not row.strip():
            continue
        if row.startswith(b";"):
            key, _, value = row[1:].partition(b":")
            headers[key.strip()] = value.strip()
            continue
        fields = row.split()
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
            changes[start] += processors
            changes[start + duration] -= processors
        else:
            counts["zero_duration"] += 1

    unix_start = int(headers[b"UnixStartTime"])
    max_processors = int(headers[b"MaxProcs"])
    if counts["records"] != metadata["records_expected"] or max_processors != metadata["max_processors_expected"]:
        raise ValueError("SDSC trace header or record count differs from the pinned input")
    offsets = Counter((unix_start + t) % original.STEP for t in starts)
    counts.update({
        "unix_start_time": unix_start,
        "max_processors_header": max_processors,
        "jobs_with_observed_start": starts.total(),
        "unique_start_timestamps": len(starts),
        "simultaneous_start_timestamps": sum(n > 1 for n in starts.values()),
        "unique_start_offsets_mod_300s": len(offsets),
        "unique_starts_on_utc_minute": sum(n for t, n in offsets.items() if t % 60 == 0),
        "unique_starts_on_utc_five_minutes": offsets[0],
    })
    return Workload(unix_start, sorted(arrivals), sorted(starts), sorted(changes.items()), dict(counts))


def split_bounds(workload):
    first = ((workload.unix_start + workload.arrivals[0] + original.HOUR) // DAY + 1) * DAY
    stop = (workload.unix_start + min(workload.arrivals[-1], workload.starts[-1])) // DAY * DAY
    days = (stop - first) // DAY
    fit_end = first + (days * 3 // 5) * DAY
    selection_end = first + (days * 4 // 5) * DAY
    return {"fit": (first, fit_end), "selection": (fit_end, selection_end), "holdout": (selection_end, stop)}


def build_probes(workload, bounds):
    next_change = occupancy = 0
    splits = {}
    for name, (first, stop) in bounds.items():
        probes = []
        for timestamp in range(first, stop - original.HORIZON, original.STEP):
            t = timestamp - workload.unix_start
            while next_change < len(workload.changes) and workload.changes[next_change][0] <= t:
                occupancy += workload.changes[next_change][1]
                next_change += 1
            start_idx = bisect_right(workload.starts, t)
            last = workload.starts[start_idx - 1] if start_idx else t - original.HOUR - 1
            next_start = workload.starts[start_idx]
            clock = datetime.fromtimestamp(timestamp, timezone.utc)
            probes.append(original.Probe(
                week=(timestamp - first) // original.WEEK,
                weekday=clock.weekday(),
                hour=clock.hour,
                occupancy=occupancy,
                age=t - last,
                recent_starts=start_idx - bisect_right(workload.starts, t - original.HOUR),
                recent_arrivals=bisect_right(workload.arrivals, t) - bisect_right(workload.arrivals, t - original.HOUR),
                gap=min(next_start - t, original.HORIZON + 1),
            ))
        splits[name] = probes
    return splits


def verify_prefix(workload, bounds, splits):
    """Compare the event sweep with independent scans at split edges and a midpoint."""
    for name, (first, stop) in bounds.items():
        rows = splits[name]
        for i in (0, len(rows) // 2, len(rows) - 1):
            t = first + i * original.STEP - workload.unix_start
            probe = rows[i]
            assert t + workload.unix_start + original.HORIZON < stop
            assert probe.occupancy == sum(delta for time, delta in workload.changes if time <= t)
            assert probe.recent_starts == sum(t - original.HOUR < time <= t for time in workload.starts)
            assert probe.recent_arrivals == sum(t - original.HOUR < time <= t for time in workload.arrivals)
            assert probe.gap == min(next(time for time in workload.starts if time > t) - t, original.HORIZON + 1)


def forecast(model, source_model, probes):
    predictions = {name: [] for name in POLICIES}
    for probe in probes:
        values = (0.0, 1.0, *original.predict(model, probe), original.predict(source_model, probe)[-1])
        for name, value in zip(POLICIES, values, strict=True):
            predictions[name].append(value)
    return predictions


def evaluate(probes, forecasts, price):
    ordered = list(zip(*(forecasts[name] for name in original.POLICIES[2:]), strict=True))
    scores, blocks, weeks = original.score(probes, ordered, price)
    transfer_columns = list(zip(*([forecasts[TRANSFER]] * len(original.POLICIES[2:])), strict=True))
    transfer_scores, transfer_blocks, _ = original.score(probes, transfer_columns, price)
    scores[TRANSFER] = transfer_scores[original.FULL]
    blocks[TRANSFER] = transfer_blocks[original.FULL]
    return scores, blocks, weeks


def paired(holdout, forecasts, blocks, week_sizes, left, right, price):
    week_differences = [(blocks[left][w] - blocks[right][w], n) for w, n in sorted(week_sizes.items())]
    generator = Random(75061201)
    bootstrap = []
    for _ in range(4000):
        selection = generator.choices(week_differences, k=len(week_differences))
        bootstrap.append(sum(value for value, _ in selection) / (100 * sum(n for _, n in selection)))
    bootstrap.sort()
    discordance = Counter()
    for probe, lp, rp in zip(holdout, forecasts[left], forecasts[right], strict=True):
        a, b = lp > price / 100, rp > price / 100
        if a != b:
            arm = "left" if a else "right"
            discordance[f"{arm}_only_actions"] += 1
            discordance[f"{arm}_only_rescues"] += probe.rescue
    return {
        "left": left,
        "right": right,
        "difference_per_probe": sum(value for value, _ in week_differences) / (100 * len(holdout)),
        "paired_week_bootstrap_95": [bootstrap[100], bootstrap[3899]],
        "holdout_weeks": len(week_sizes),
        "weeks_favoring_left": sum(value > 0 for value, _ in week_differences),
        "weeks_favoring_right": sum(value < 0 for value, _ in week_differences),
        "discordance": dict(discordance),
    }


def experiment(splits, source_model):
    model = original.fit(splits["fit"])
    validation, holdout = splits["selection"], splits["holdout"]
    validation_predictions = forecast(model, source_model, validation)
    test_predictions = forecast(model, source_model, holdout)
    support = {}
    for name, registry in (("hpc2n_model", source_model), ("sdsc_model", model)):
        counts = [registry[-1].get(original.keys(probe)[-1], (0, 0))[1] for probe in holdout]
        support[name] = {"any_training_probes": sum(n > 0 for n in counts), "at_least_40_training_probes": sum(n >= 40 for n in counts)}

    results = {}
    for price in original.PRICES:
        dev, _, _ = evaluate(validation, validation_predictions, price)
        comparator = max(BASELINES, key=lambda name: dev[name]["priced_payoff_per_probe"])
        test, blocks, weeks = evaluate(holdout, test_predictions, price)
        contrasts = {
            "rate_minus_sdsc_full_history": (original.RATE, original.FULL),
            "rate_minus_hpc2n_full_history": (original.RATE, TRANSFER),
            "sdsc_full_history_minus_selected": (original.FULL, comparator),
        }
        results[str(price)] = {
            "selected_baseline": comparator,
            "validation": dev,
            "holdout": test,
            "contrasts": {key: paired(holdout, test_predictions, blocks, weeks, *pair, price) for key, pair in contrasts.items()},
        }
    return {"holdout_full_history_cell_support": support, "prices": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(gettempdir()) / "compute_coordination_trace_transfer")
    parser.add_argument("--sdsc", type=Path, help="Check and use a local copy of the pinned SDSC SWF")
    parser.add_argument("--hpc2n", type=Path, help="Check and use a local copy of the pinned HPC2N SWF")
    parser.add_argument("--out", type=Path, default=HERE / "results.json")
    args = parser.parse_args()

    data, metadata = read_sdsc(args.cache, args.sdsc)
    workload = parse_sdsc(data, metadata)
    bounds = split_bounds(workload)
    splits = build_probes(workload, bounds)
    if (len({p.week for p in splits["holdout"]}) < 10
            or workload.diagnostics["unique_start_offsets_mod_300s"] <= 60
            or len({p.rescue for p in splits["fit"]}) < 2):
        raise ValueError("SDSC trace lacks the predeclared timestamp or label support")
    verify_prefix(workload, bounds, splits)
    first, last = bounds["fit"][0], bounds["holdout"][1]
    workload.diagnostics["longest_start_gap_seconds_within_study"] = max(
        stop - begin for begin, stop in zip(workload.starts, workload.starts[1:])
        if first <= workload.unix_start + begin < workload.unix_start + stop < last
    )

    hpc2n_data, hpc2n_metadata = original.read_workload(args.cache, args.hpc2n)
    *hpc2n_events, hpc2n_diagnostics = original.parse_workload(hpc2n_data)
    if hpc2n_diagnostics["records"] != hpc2n_metadata["records_expected"]:
        raise ValueError("HPC2N trace has unexpected record count")
    hpc2n_fit = original.build_probes(*hpc2n_events)["fit"]
    source_model = original.fit(hpc2n_fit)
    source_capacity = hpc2n_diagnostics["max_processors_header"]
    target_capacity = workload.diagnostics["max_processors_header"]
    rescaled = {
        name: [replace(probe, occupancy=probe.occupancy * source_capacity / target_capacity) for probe in probes]
        for name, probes in splits.items()
    }
    result = {
        "trace": metadata,
        "plan_sha256": sha256(original.normalized_input((HERE / "PLAN.md").read_bytes())).hexdigest(),
        "original_study_sha256": sha256(original.normalized_input(Path(original.__file__).read_bytes())).hexdigest(),
        "trace_diagnostics": workload.diagnostics,
        "hpc2n_fit": {"utc_start": original.PAST_SPLITS[0][1], "utc_stop_exclusive": original.PAST_SPLITS[0][2], "probes": len(hpc2n_fit), "normalized_sha256": hpc2n_metadata["normalized_sha256"]},
        "splits": {
            name: {
                "utc_start": datetime.fromtimestamp(first, timezone.utc).date().isoformat(),
                "utc_stop_exclusive": datetime.fromtimestamp(stop, timezone.utc).date().isoformat(),
                **original.describe(splits[name]),
            }
            for name, (first, stop) in bounds.items()
        },
        "primary_price": original.PRICES[0],
        "capacity_normalized": experiment(rescaled, source_model),
        "raw_processors": experiment(splits, source_model),
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
