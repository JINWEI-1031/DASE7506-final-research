"""Extend the frozen independent queue check to all policies, loads and forecasts.

The first two 64-bit draws from Random(session_seed) seed the A and B job
streams. As in independent.py, each tick draws a state transition, then an
arrival; qualifying arrivals draw actual service, slack, A's mark and tie key.
The third seed drives a separate Random stream for errors in A-then-B job
generation order. Every arm receives the same jobs and forecasts within a cell.
"""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random

from independent import Job, jobs_for as primary_jobs_for


HERE = Path(__file__).resolve().parent
SEEDS = range(12849601, 12849729)
LOADS = (0.60, 0.95, 1.30)
POLICIES = ("FCFS", "EDF", "SPT")
FORECASTS = ("exact", "plus_or_minus_2")
METRICS = (
    "offered", "starts", "completions", "on_time", "terminal_misses", "drops",
    "late_completions", "queue_wait_ticks", "service_ticks", "late_service_ticks",
)
COHORTS = ("A", "B", "pooled")


def jobs_for(seed, load):
    session = random.Random(seed)
    jobs = []
    for owner in "AB":
        rng = random.Random(session.getrandbits(64))
        high = rng.random() < 0.5
        for tick in range(600):
            if rng.random() < 1 / 40:
                high = not high
            if rng.random() >= load / 14 * (1.5 if high else 0.5):
                continue
            duration = rng.randint(2, 12)
            deadline = tick + duration + rng.randint(4, 28)
            marked = owner == "A" and rng.random() < 0.35
            jobs.append(Job(owner, tick, duration, deadline, marked, rng.random()))
    error_rng = random.Random(session.getrandbits(64))
    estimates = {job: max(1, job.duration + error_rng.choice((-2, 2))) for job in jobs}
    return jobs, estimates


def schedule(jobs, estimate, policy, permission_ticks):
    releases = {job: job.offer + permission_ticks * job.needs_permission for job in jobs}
    prior = {"FCFS": releases, "EDF": {job: job.deadline for job in jobs}, "SPT": estimate}[policy]
    arrivals = sorted(jobs, key=releases.__getitem__)
    tick = cursor = 0
    waiting = []
    records = {}
    while cursor < len(arrivals) or waiting:
        if not waiting:
            tick = max(tick, releases[arrivals[cursor]])
        while cursor < len(arrivals) and releases[arrivals[cursor]] <= tick:
            waiting.append(arrivals[cursor])
            cursor += 1

        if policy != "FCFS":
            feasible = []
            for job in waiting:
                if tick + estimate[job] <= job.deadline:
                    feasible.append(job)
                else:
                    records[job] = (releases[job], None, None, tick)
            waiting = feasible
        if waiting:
            job = min(waiting, key=lambda candidate: (prior[candidate], candidate.tie))
            waiting.remove(job)
            finish = tick + job.duration
            records[job] = (releases[job], tick, finish, None)
            tick = finish
    assert len(records) == len(jobs)
    return records


def counts(records):
    owners = {cohort: Counter({metric: 0 for metric in METRICS}) for cohort in COHORTS}
    for job, (release, start, finish, drop) in records.items():
        counter = owners[job.owner]
        counter["offered"] += 1
        if drop is not None:
            counter["drops"] += 1
            counter["terminal_misses"] += 1
            continue
        counter["starts"] += 1
        counter["completions"] += 1
        counter["queue_wait_ticks"] += start - release
        counter["service_ticks"] += job.duration
        if finish <= job.deadline:
            counter["on_time"] += 1
        else:
            counter["late_completions"] += 1
            counter["terminal_misses"] += 1
            counter["late_service_ticks"] += job.duration
    owners["pooled"] = owners["A"].copy()
    owners["pooled"].update(owners["B"])
    return owners


def rates(summary):
    offered = summary["offered"]
    return {
        metric: (summary[metric] * 100 / offered if offered else None)
        for metric in METRICS
        if metric not in ("offered", "queue_wait_ticks")
    } | {
        "mean_wait_ticks_among_starts": (
            summary["queue_wait_ticks"] / summary["starts"] if summary["starts"] else None
        )
    }


def summarize(rows):
    totals = {}
    for cohort in COHORTS:
        active = Counter()
        inert = Counter()
        for first, second in rows:
            active.update(first[cohort])
            inert.update(second[cohort])
        active_rates = rates(active)
        inert_rates = rates(inert)
        totals[cohort] = {
            "active": active,
            "inert": inert,
            "active_minus_inert": {metric: active[metric] - inert[metric] for metric in METRICS},
            "active_minus_inert_rates": {
                metric: active_rates[metric] - inert_rates[metric] for metric in active_rates
            },
        }
    deltas = [
        [first[cohort]["on_time"] - second[cohort]["on_time"] for cohort in COHORTS]
        for first, second in rows
    ]
    return {
        "totals": totals,
        "per_seed_on_time_delta_A_B_pooled": deltas,
        "session_signs": {
            "A_gain_B_loss": sum(a > 0 > b for a, b, _ in deltas),
            "A_loss_B_gain": sum(a < 0 < b for a, b, _ in deltas),
            "pooled_gain": sum(pooled > 0 for _, _, pooled in deltas),
            "pooled_loss": sum(pooled < 0 for _, _, pooled in deltas),
            "pooled_tie": sum(pooled == 0 for _, _, pooled in deltas),
        },
    }


def run_cell(sessions, policy, forecast):
    rows = []
    equality_checks = Counter()
    wire_bytes = Counter()
    for jobs, errors in sessions:
        estimate = {job: job.duration for job in jobs} if forecast == "exact" else errors
        active = schedule(jobs, estimate, policy, 2)
        inert = schedule(jobs, estimate, policy, 7)
        wait = schedule(jobs, estimate, policy, 7)
        assert inert == wait
        equality_checks["inert_wait_full_records"] += 1
        marked = sum(job.needs_permission for job in jobs)
        wire_bytes.update(active=128 * marked, inert=128 * marked, wait=64 * marked)
        if forecast == "exact":
            equal_timing_active = schedule(jobs, estimate, policy, 7)
            assert equal_timing_active == inert
            equality_checks["equal_timing_active_inert_full_records"] += 1
            b_jobs = [job for job in jobs if job.owner == "B"]
            assert schedule(b_jobs, estimate, policy, 2) == schedule(b_jobs, estimate, policy, 7)
            equality_checks["isolated_B_full_records"] += 1
        rows.append((counts(active), counts(inert)))
    assert wire_bytes["active"] == wire_bytes["inert"]
    return dict(policy=policy, forecast=forecast, checks=equality_checks, wire_bytes=wire_bytes,
                **summarize(rows))


def main():
    primary = json.loads((HERE / "independent_results.json").read_bytes())
    for source, expected in primary["sha256"].items():
        assert sha256((HERE / source).read_bytes()).hexdigest() == expected
    cells = []
    for load in LOADS:
        sessions = [jobs_for(seed, load) for seed in SEEDS]
        if load == 0.95:
            assert all(jobs == primary_jobs_for(seed) for (jobs, _), seed in zip(sessions, SEEDS))
        for policy in POLICIES:
            for forecast in FORECASTS:
                cell = dict(offered_load=load, **run_cell(sessions, policy, forecast))
                if (load, policy, forecast) == (0.95, "EDF", "exact"):
                    for row, deltas in zip(primary["sessions"], cell["per_seed_on_time_delta_A_B_pooled"]):
                        assert deltas == [row[cohort]["delta"] for cohort in COHORTS]
                    for cohort in COHORTS:
                        expected = primary["totals"][cohort]
                        observed = cell["totals"][cohort]
                        assert observed["active"]["on_time"] == expected["active_on_time"]
                        assert observed["inert"]["on_time"] == expected["inert_on_time"]
                        assert observed["active"]["offered"] == observed["inert"]["offered"] == expected["offered"]
                    assert cell["session_signs"] == primary["session_signs"]
                    cell["paired_percentile_95_ci_on_time_per_100_offered"] = {
                        cohort: primary["totals"][cohort]["interval_95"] for cohort in COHORTS
                    }
                    cell["break_even_A_value_relative_to_B"] = primary["break_even_A_value_relative_to_B"]
                cells.append(cell)
    result = {
        "design": {
            "session_seeds": list(SEEDS),
            "eligibility_delay_marked_jobs": {"active": 2, "inert": 7, "wait": 7},
            "actual_duration_error": "none; errors affect dispatcher estimates only",
            "admission": "exact/estimated feasible EDF and SPT; all released jobs for FCFS",
            "dispatcher_information": "already released jobs and their fields only",
            "wire": "64 bytes per early or routine packet; no scheduler load or per-byte charge",
            "net_value": "no monetary charge or revenue modeled; only primary count-based break-even",
            "intervals": "4,000 paired whole-session resamples for primary only, from independent_results.json",
            "rates": "per 100 offered jobs, except mean queue wait per arm's starts",
            "queue_wait_origin": "eligibility, excluding permission delay",
        },
        "sha256": {
            name: sha256((HERE / name).read_bytes()).hexdigest()
            for name in ("PROTOCOL.md", "independent.py", "independent_results.json", "independent_grid.py")
        },
        "cells": cells,
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
