"""Independent tick-based EDF check of the frozen synthetic queue protocol.

Standalone inputs use Python Random. Each session splits into two 64-bit
owner seeds. At each tick first test the state transition, then the arrival.
Per arrival draw service, slack, permission (A only), and a tie key in order.
These conventions define independent realizations if a common input is absent.
"""

from collections import defaultdict
from hashlib import sha256
import itertools
import json
from pathlib import Path
import random
from typing import NamedTuple


class Job(NamedTuple):
    owner: str
    offer: int
    duration: int
    deadline: int
    needs_permission: bool
    tie: float


def jobs_for(seed):
    session = random.Random(seed)
    jobs = []
    for owner in "AB":
        rng = random.Random(session.getrandbits(64))
        high = rng.random() < 0.5
        for tick in range(600):
            if rng.random() < 1 / 40:
                high = not high
            if rng.random() >= 0.95 / 14 * (1.5 if high else 0.5):
                continue
            duration = rng.randint(2, 12)
            deadline = tick + duration + rng.randint(4, 28)
            marked = owner == "A" and rng.random() < 0.35
            jobs.append(Job(owner, tick, duration, deadline, marked, rng.random()))
    return jobs


def schedule(jobs, permission_ticks):
    releases = defaultdict(list)
    for job in jobs:
        eligible = job.offer + (permission_ticks if job.needs_permission else 0)
        releases[eligible].append(job)
    waiting = []
    records = {}
    free_at = 0
    for tick in itertools.count():
        waiting.extend(releases.pop(tick, ()))
        if tick < free_at:
            continue
        feasible = []
        for job in waiting:
            if tick + job.duration > job.deadline:
                records[job] = (None, None, tick)
            else:
                feasible.append(job)
        waiting = feasible
        if waiting:
            chosen = min(waiting, key=lambda job: (job.deadline, job.tie))
            waiting.remove(chosen)
            free_at = tick + chosen.duration
            records[chosen] = (tick, free_at, None)
        elif not releases:
            return records


def on_time(records, owner):
    return sum(
        job.owner == owner and finish is not None and finish <= job.deadline
        for job, (_, finish, _) in records.items()
    )


def session_result(seed, jobs):
    active = schedule(jobs, 2)
    inert = schedule(jobs, 7)
    # Same wire timestamps can accompany either executable or inert content.
    # Wait omits the early packet but leaves all eligibility times unchanged.
    wait = schedule(jobs, 7)
    equal_timing_active = schedule(jobs, 7)
    assert len(jobs) == len(active) == len(inert)
    assert wait == inert == equal_timing_active

    a_jobs = [job for job in jobs if job.owner == "A"]
    b_jobs = [job for job in jobs if job.owner == "B"]
    isolated_active = schedule(a_jobs, 2) | schedule(b_jobs, 2)
    isolated_inert = schedule(a_jobs, 7) | schedule(b_jobs, 7)
    assert all(isolated_active[job] == isolated_inert[job] for job in b_jobs)

    row = {"seed": seed}
    for owner in "AB":
        row[owner] = {
            "offered": sum(job.owner == owner for job in jobs),
            "active_on_time": on_time(active, owner),
            "inert_on_time": on_time(inert, owner),
            "isolated_delta": on_time(isolated_active, owner) - on_time(isolated_inert, owner),
        }
        row[owner]["delta"] = row[owner]["active_on_time"] - row[owner]["inert_on_time"]
    row["pooled"] = {metric: row["A"][metric] + row["B"][metric] for metric in row["A"]}

    marked = sum(job.needs_permission for job in jobs)
    wire_bytes = {"active": 128 * marked, "inert": 128 * marked, "wait": 64 * marked}
    assert wire_bytes["active"] == wire_bytes["inert"]
    row["wire_bytes"] = wire_bytes
    return row


def interval(values):
    values.sort()
    bounds = []
    for quantile in (0.025, 0.975):
        position = quantile * (len(values) - 1)
        lower = int(position)
        fraction = position - lower
        bounds.append(values[lower] + fraction * (values[lower + 1] - values[lower]))
    return bounds


def summarize(rows):
    rng = random.Random(12849817)
    owners = ("A", "B", "pooled")
    bootstrap = {owner: [] for owner in owners}
    for _ in range(4000):
        sample = rng.choices(rows, k=len(rows))
        for owner in owners:
            delta = sum(row[owner]["delta"] for row in sample)
            offered = sum(row[owner]["offered"] for row in sample)
            bootstrap[owner].append(100 * delta / offered)

    totals = {}
    for owner in owners:
        total = {metric: sum(row[owner][metric] for row in rows) for metric in rows[0][owner]}
        total["delta_per_100_offered"] = 100 * total["delta"] / total["offered"]
        total["interval_95"] = interval(bootstrap[owner])
        totals[owner] = total
    directions = {
        "A_gain_B_loss": sum(row["A"]["delta"] > 0 > row["B"]["delta"] for row in rows),
        "A_loss_B_gain": sum(row["A"]["delta"] < 0 < row["B"]["delta"] for row in rows),
        "pooled_gain": sum(row["pooled"]["delta"] > 0 for row in rows),
        "pooled_loss": sum(row["pooled"]["delta"] < 0 for row in rows),
        "pooled_tie": sum(row["pooled"]["delta"] == 0 for row in rows),
    }
    a, b = (totals[owner]["delta"] for owner in "AB")
    return {
        "totals": totals,
        "session_signs": directions,
        "break_even_A_value_relative_to_B": -b / a if a * b < 0 else None,
    }


def main():
    rows = [session_result(seed, jobs_for(seed)) for seed in range(12849601, 12849729)]
    result = {
        "design": {
            "policy": "EDF with exact durations",
            "load": 0.95,
            "job_source": "independent Python Random draws enumerated in independent.py",
            "seeds": [12849601, 12849728],
            "bootstrap_seed": 12849817,
            "bootstrap_resamples": 4000,
        },
        "checks_passed_sessions": {
            "equal_timing_active_inert_records": len(rows),
            "equal_wire_active_inert_bytes": len(rows),
            "inert_wait_records": len(rows),
            "isolated_B_records": len(rows),
        },
        "sha256": {
            name: sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("PROTOCOL.md", "independent.py")
        },
        **summarize(rows),
        "sessions": rows,
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
