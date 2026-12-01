"""Verify the single-target owner-priority condition with an independent tick scheduler."""

from itertools import combinations_with_replacement, groupby, product
import json


def schedule(calendar, eligibility, duration, resume_overhead):
    remaining = duration
    interrupted = False
    trace = []
    for tick, owner_busy in enumerate(calendar):
        if owner_busy:
            trace.append("O")
            interrupted = 0 < remaining < duration
        elif tick < eligibility or remaining == 0:
            trace.append(".")
        elif interrupted and resume_overhead:
            trace.append("R")
            interrupted = False
        else:
            trace.append("T")
            remaining -= 1
            interrupted = False
    return remaining == 0, "".join(trace)


def effective_capacity(calendar, eligibility):
    free_runs = [
        sum(1 for _ in run)
        for busy, run in groupby(calendar[eligibility:])
        if not busy
    ]
    return sum(length - int(index > 0) for index, length in enumerate(free_runs))


def empty_counts():
    return dict(
        rescue=0,
        rescue_false_positive=0,
        rescue_false_negative=0,
        early_completion_mismatch=0,
        late_completion_mismatch=0,
        owner_path_mismatch=0,
    )


def exhaustive(deadline):
    counts = {
        "costless_with_raw_capacity": empty_counts(),
        "overhead_with_raw_capacity": empty_counts(),
        "overhead_with_effective_capacity": empty_counts(),
    }
    cases = 0
    for calendar in product((0, 1), repeat=deadline):
        baseline_owner = tuple(tick for tick, busy in enumerate(calendar) if busy)
        raw = [calendar[tick:].count(0) for tick in range(deadline + 1)]
        adjusted = [effective_capacity(calendar, tick) for tick in range(deadline + 1)]
        for early, late in combinations_with_replacement(range(deadline + 1), 2):
            for duration in range(1, deadline + 1):
                cases += 1
                costless_early = schedule(calendar, early, duration, False)
                costless_late = schedule(calendar, late, duration, False)
                overhead_early = schedule(calendar, early, duration, True)
                overhead_late = schedule(calendar, late, duration, True)
                variants = {
                    "costless_with_raw_capacity": (costless_early, costless_late, raw),
                    "overhead_with_raw_capacity": (overhead_early, overhead_late, raw),
                    "overhead_with_effective_capacity": (overhead_early, overhead_late, adjusted),
                }
                for variant, (first, second, capacity) in variants.items():
                    tally = counts[variant]
                    finishes_early, trace_early = first
                    finishes_late, trace_late = second
                    predicts_rescue = capacity[early] >= duration > capacity[late]
                    rescues = finishes_early and not finishes_late
                    tally["rescue"] += rescues
                    tally["rescue_false_positive"] += predicts_rescue and not rescues
                    tally["rescue_false_negative"] += rescues and not predicts_rescue
                    tally["early_completion_mismatch"] += finishes_early != (capacity[early] >= duration)
                    tally["late_completion_mismatch"] += finishes_late != (capacity[late] >= duration)
                    owner_paths = [
                        tuple(i for i, actor in enumerate(trace) if actor == "O")
                        for trace in (trace_early, trace_late)
                    ]
                    tally["owner_path_mismatch"] += any(path != baseline_owner for path in owner_paths)
    for variant in ("costless_with_raw_capacity", "overhead_with_effective_capacity"):
        assert all(count == 0 for metric, count in counts[variant].items() if metric != "rescue")
    assert counts["overhead_with_raw_capacity"]["owner_path_mismatch"] == 0
    return {"deadline": deadline, "calendars": 2**deadline, "cases": cases, "variants": counts}


def nonpreemptive_schedule(eligibility, target_not_before=0):
    """Run the two-job example to completion, allowing a deliberate target hold."""
    release = {"O": 1, "T": eligibility}
    duration = {"O": 1, "T": 2}
    completion = {}
    trace = []
    while len(completion) != len(duration):
        tick = len(trace)
        for actor in ("O", "T"):
            if actor in completion or tick < release[actor]:
                continue
            if actor == "T" and tick < target_not_before:
                continue
            trace.extend(actor * duration[actor])
            completion[actor] = len(trace)
            break
        else:
            trace.append(".")
    return {
        "trace": "".join(trace),
        "owner_completion": completion["O"],
        "target_completion": completion["T"],
        "owner_on_time": completion["O"] <= 2,
        "target_on_time": completion["T"] <= 4,
    }


def example_results():
    nonpreemptive = {
        "late_immediate_dispatch": nonpreemptive_schedule(3),
        "early_immediate_dispatch": nonpreemptive_schedule(0),
        "early_target_hold_until_2": nonpreemptive_schedule(0, target_not_before=2),
    }
    assert [(case["owner_on_time"], case["target_on_time"]) for case in nonpreemptive.values()] == [
        (True, False), (False, True), (True, True)
    ]
    overhead_examples = {}
    for label, calendar, late in (
        ("false_positive", (0, 1, 0), 2),
        ("false_negative", (0, 0, 1, 0), 1),
    ):
        early, duration = 0, 2
        first, second = (schedule(calendar, tick, duration, True) for tick in (early, late))
        raw = [calendar[tick:].count(0) for tick in (early, late)]
        adjusted = [effective_capacity(calendar, tick) for tick in (early, late)]
        predicts_rescue = raw[0] >= duration > raw[1]
        rescues = first[0] and not second[0]
        assert (predicts_rescue, rescues) == (label == "false_positive", label == "false_negative")
        overhead_examples[label] = {
            "owner_busy_bitmap": "".join(map(str, calendar)),
            "early": early, "late": late, "duration": duration,
            "raw_capacity": raw, "effective_capacity": adjusted,
            "early_trace": first[1], "late_trace": second[1],
        }
    return {"nonpreemptive": nonpreemptive, "overhead": overhead_examples}


if __name__ == "__main__":
    print(json.dumps({"enumeration": exhaustive(7), "examples": example_results()}, indent=2))
