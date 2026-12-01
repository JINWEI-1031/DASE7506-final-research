"""Replay a synthetic permission intervention on the Azure Code arrivals."""

import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from heapq import heappop, heappush
import io
import json
from pathlib import Path
from random import Random
from tempfile import gettempdir
from urllib.request import urlopen


HERE = Path(__file__).resolve().parent
SECOND = 10_000_000
WARMUP = 600 * SECOND
BLOCK = 300 * SECOND
BLOCK_COUNT = 9
STOP = WARMUP + BLOCK_COUNT * BLOCK
EARLY = SECOND // 10
ROUTINE = 35 * SECOND // 100
WORLDS = {"executable": (64, 64), "inert": (64, 64), "wait": (0, 64)}
SCENARIOS = {
    "main": (16, Fraction(1), Fraction(1)),
    "speed_0.8": (16, Fraction(4, 5), Fraction(1)),
    "speed_1.2": (16, Fraction(6, 5), Fraction(1)),
    "slack_0.5": (16, Fraction(1), Fraction(1, 2)),
    "slack_2": (16, Fraction(1), Fraction(2)),
    "context_1_4": (4, Fraction(1), Fraction(1)),
    "context_1_64": (64, Fraction(1), Fraction(1)),
}


@dataclass(frozen=True)
class Offer:
    index: int
    time: int
    context: int
    generated: int
    owner: str
    needs_permission: bool
    slack_steps: int


@dataclass(frozen=True)
class Job:
    offer: Offer
    demand: int
    deadline: int
    release: int

    @property
    def priority(self):
        return self.deadline, self.release, self.offer.index


def timestamp(text):
    whole, fraction = text.split(".")
    if len(fraction) != 7 or not fraction.isdecimal():
        raise ValueError(f"Unexpected timestamp precision: {text}")
    clock = datetime.fromisoformat(whole)
    seconds = clock.toordinal() * 86400 + clock.hour * 3600 + clock.minute * 60 + clock.second
    return seconds * SECOND + int(fraction)


def read_offers(trace):
    source = json.loads((HERE / "source.json").read_text(encoding="utf-8"))
    cache = Path(gettempdir()) / "compute_coordination_azure_queue" / source["filename"]
    needs_download = trace is None and not cache.is_file()
    if needs_download:
        with urlopen(source["url"], timeout=40) as response:
            data = response.read()
    else:
        data = (trace or cache).read_bytes()
    if sha256(data).hexdigest() != source["sha256"]:
        raise ValueError("CSV digest differs from the pinned Azure download")
    if needs_download:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(data)

    rows = csv.DictReader(io.StringIO(data.decode("utf-8")))
    if rows.fieldnames != ["TIMESTAMP", "ContextTokens", "GeneratedTokens"]:
        raise ValueError("Unexpected Azure CSV schema")
    role_rng, permission_rng, slack_rng = (Random(75060027 + i) for i in range(3))
    offers = []
    for i, row in enumerate(rows):
        text = row["TIMESTAMP"]
        stamp = timestamp(text)
        if i == 0:
            first, first_text = stamp, text
        role = "A" if role_rng.random() < 0.5 else "B"
        permission = permission_rng.random() < 0.35 and role == "A"
        context, generated = int(row["ContextTokens"]), int(row["GeneratedTokens"])
        if min(context, generated) < 0:
            raise ValueError("The token trace contains negative counts")
        offers.append(Offer(i, stamp - first, context, generated, role, permission, slack_rng.randint(4, 28)))
    times = [offer.time for offer in offers]
    if times != sorted(times) or times[-1] < STOP:
        raise ValueError("Trace is unordered or does not cover the registered scoring span")
    return offers, {
        "pinned_source": source,
        "coverage": {
            "first_displayed_timestamp": first_text,
            "last_displayed_timestamp": text,
            "elapsed_seconds": times[-1] / SECOND,
            "distinct_invocation_timestamps": len(set(times)),
            "minimum_consecutive_gap_seconds": min(right - left for left, right in zip(times, times[1:])) / SECOND,
            "warmup_requests": sum(t < WARMUP for t in times),
            "scored_requests": sum(WARMUP <= t < STOP for t in times),
            "post_score_requests": sum(t >= STOP for t in times),
            "requests_total": len(offers),
        },
    }


def service_model(offers, context_divisor, speed_scale):
    work = [offer.context + context_divisor * offer.generated for offer in offers]
    warmup_work = sum(units for offer, units in zip(offers, work, strict=True) if offer.time < WARMUP)
    speed = Fraction(warmup_work * SECOND, WARMUP * context_divisor) / Fraction(95, 100) * speed_scale
    factor = Fraction(SECOND, context_divisor) / speed
    numer, denom = factor.numerator, factor.denominator
    return [(units * numer + denom - 1) // denom for units in work], speed


def make_jobs(offers, demands, slack_scale, world, early=EARLY):
    lag = early if world == "executable" else ROUTINE
    return [Job(
        offer,
        demand,
        offer.time + demand + int(slack_scale * offer.slack_steps * (SECOND // 20)),
        offer.time + lag * offer.needs_permission,
    ) for offer, demand in zip(offers, demands, strict=True)]


def dispatch(jobs):
    """Schedule by deadline, discarding jobs whose last feasible start has passed."""
    releases = iter(sorted(jobs, key=lambda job: (job.release, job.offer.index)))
    forthcoming = next(releases, None)
    by_deadline, by_last_start = [], []
    pending, records = {}, {}
    clock = 0
    while forthcoming is not None or pending:
        if not pending:
            clock = max(clock, forthcoming.release)
        while forthcoming is not None and forthcoming.release <= clock:
            index = forthcoming.offer.index
            pending[index] = forthcoming
            heappush(by_deadline, forthcoming.priority)
            heappush(by_last_start, (forthcoming.deadline - forthcoming.demand, index))
            forthcoming = next(releases, None)
        while by_last_start and by_last_start[0][0] < clock:
            _, index = heappop(by_last_start)
            if index in pending:
                del pending[index]
                records[index] = (None, None)
        while by_deadline and by_deadline[0][2] not in pending:
            heappop(by_deadline)
        if by_deadline:
            _, _, index = heappop(by_deadline)
            finish = clock + pending.pop(index).demand
            records[index] = (clock, finish)
            clock = finish
    return records


def reference_dispatch(jobs):
    """Reference scheduler using no heaps or last-feasible-start index."""
    admitted, outcomes = [], {}
    arrivals = sorted(jobs, key=lambda job: (job.release, job.offer.index))
    i = clock = 0
    while i < len(arrivals) or admitted:
        if not admitted:
            clock = max(clock, arrivals[i].release)
        while i < len(arrivals) and arrivals[i].release <= clock:
            admitted.append(arrivals[i])
            i += 1
        feasible = []
        for job in admitted:
            if clock + job.demand <= job.deadline:
                feasible.append(job)
            else:
                outcomes[job.offer.index] = (None, None)
        admitted = feasible
        if feasible:
            selected = min(feasible, key=lambda job: job.priority)
            admitted.remove(selected)
            outcomes[selected.offer.index] = (clock, clock + selected.demand)
            clock += selected.demand
    return outcomes


def scored_blocks(offers, active, inert):
    blocks = [{owner: defaultdict(int) for owner in ("A", "B")} for _ in range(BLOCK_COUNT)]
    for offer in offers:
        if not WARMUP <= offer.time < STOP:
            continue
        totals = blocks[(offer.time - WARMUP) // BLOCK][offer.owner]
        totals["offered"] += 1
        totals["requiring_permission"] += offer.needs_permission
        for name, records in (("active", active), ("inert", inert)):
            start, finish = records[offer.index]
            totals[f"{name}_on_time"] += start is not None
            totals[f"{name}_service_ticks"] += 0 if start is None else finish - start
    return blocks


def pooled_summary(blocks):
    generator = Random(75060030)
    draws = [generator.choices(blocks, k=len(blocks)) for _ in range(4000)]
    results = {}
    for label, owners in (("A", "A"), ("B", "B"), ("pooled", "AB")):
        def total(sample, key):
            return sum(block[owner][key] for block in sample for owner in owners)

        def effect(sample):
            return 100 * (total(sample, "active_on_time") - total(sample, "inert_on_time")) / total(sample, "offered")

        n = total(blocks, "offered")
        active, inert = total(blocks, "active_on_time"), total(blocks, "inert_on_time")
        interval = sorted(effect(sample) for sample in draws)
        results[label] = {
            "offered": n,
            "requiring_permission": total(blocks, "requiring_permission"),
            "active_on_time": active,
            "inert_on_time": inert,
            "difference_on_time_count": active - inert,
            "difference_per_100": effect(blocks),
            "paired_block_bootstrap_95": [interval[100], interval[3899]],
            "active_service_seconds": total(blocks, "active_service_ticks") / SECOND,
            "inert_service_seconds": total(blocks, "inert_service_ticks") / SECOND,
        }
    a, b = (results[owner]["difference_on_time_count"] for owner in ("A", "B"))
    results["relative_value_of_a_completion_for_break_even"] = -b / a if a * b < 0 else None
    return results


def run(offers):
    results = {}
    for label, (divisor, speed_scale, slack_scale) in SCENARIOS.items():
        service, speed = service_model(offers, divisor, speed_scale)
        active_jobs = make_jobs(offers, service, slack_scale, "executable")
        inert_jobs = make_jobs(offers, service, slack_scale, "inert")
        active, inert = dispatch(active_jobs), dispatch(inert_jobs)
        if label == "main":
            assert active == reference_dispatch(active_jobs)
            assert inert == reference_dispatch(inert_jobs)
            # Equal early and routine release times collapse active to inert.
            assert inert == dispatch(make_jobs(offers, service, slack_scale, "executable", early=ROUTINE))
            # Requesting no early packet does not advance any release time.
            assert inert == dispatch(make_jobs(offers, service, slack_scale, "wait"))
            assert WORLDS["executable"] == WORLDS["inert"]
            assert all(
                a.deadline == b.deadline and a.demand == b.demand
                and b.release - a.release == (ROUTINE - EARLY) * a.offer.needs_permission
                for a, b in zip(active_jobs, inert_jobs, strict=True)
            )
            def isolated_records(jobs):
                return dispatch([job for job in jobs if job.offer.owner == "B"])

            assert isolated_records(active_jobs) == isolated_records(inert_jobs)
        blocks = scored_blocks(offers, active, inert)
        results[label] = {
            "context_divisor": divisor,
            "speed_multiplier": float(speed_scale),
            "slack_multiplier": float(slack_scale),
            "assumed_proxy_units_per_second": float(speed),
            "held_out_offered_load": sum(demand for offer, demand in zip(offers, service, strict=True) if WARMUP <= offer.time < STOP) / (STOP - WARMUP),
            "outcomes": pooled_summary(blocks),
            "blocks": blocks,
        }
    results["controls"] = {
        "heap_and_reference_match_every_record": True,
        "zero_release_advancement_matches_inert": True,
        "wait_matches_inert": True,
        "isolated_b_records_match": True,
    }
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--out", type=Path, default=HERE / "results.json")
    args = parser.parse_args()
    offers, metadata = read_offers(args.trace)
    result = {
        **metadata,
        "plan_sha256": sha256((HERE / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
        "main_score_window_seconds": [WARMUP / SECOND, STOP / SECOND],
        "score_block_seconds": BLOCK / SECOND,
        "worlds": {name: {"early_bytes": early, "routine_bytes": routine} for name, (early, routine) in WORLDS.items()},
        **run(offers),
    }
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
