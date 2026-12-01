"""Deterministic contracts for the live early-inquiry experiment."""
from __future__ import annotations

import random
import sys
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "resource"))

from language import Quote
from scenarios import render
from simulation import OTHER, Case, Notice

SPLITS = {
    "fit": (range(75063000, 75063012), ("development",), 40),
    "select": (range(75063100, 75063108), ("development",), 40),
    "test": (range(75063400, 75063416), ("ordinary", "mixed", "short", "costly_stale"), 24),
}

MODE_RATES = {
    "development": (54, 33, 13),
    "ordinary": (100, 0, 0),
    "mixed": (45, 32, 23),
    "short": (12, 80, 8),
    "costly_stale": (15, 18, 67),
}


def make_contract(seed, split, stratum, index):
    rng = random.Random(f"live-inquiry-v1/{seed}/{stratum}/{index}")
    latency = rng.choice((1, 2, 2, 3))
    owner = rng.choice("AB")
    peer = OTHER[owner]
    mode = rng.choices(("ordinary", "release", "stale"), weights=MODE_RATES[stratum])[0]
    decision_tick = rng.randint(1, 9)
    first_possible_release = decision_tick + 2 * latency

    if mode == "ordinary":
        first = rng.randint(4, 16)
        starts = tuple(first + 6 * i + rng.randint(0, 2) for i in range(4))
        owners = tuple(rng.choice("AB") for _ in starts)
    else:
        first = first_possible_release + latency + rng.randint(1, 4)
        starts = tuple(first + 5 * i + rng.randint(0, 2) for i in range(4))
        owners = (owner, owner, rng.choice("AB"), rng.choice("AB"))
    expensive = stratum == "costly_stale"
    costs = tuple(rng.randrange(6, 20) if expensive else rng.randrange(0, 11) for _ in starts)
    final = starts[-1] + 1
    events = {}

    def add(tick, user, quote):
        events[tick, user] = quote

    def random_quote(tick):
        values = tuple(rng.choice((-1, 0, 0, 2, 5, 8, 12, 16, 20)) for _ in starts)
        return Quote(values, rng.randrange(5), rng.randrange(4),
                     rng.choice((tick + 2, tick + 5, tick + 10, final)))

    if mode == "ordinary":
        add(0, "A", random_quote(0))
        add(0, "B", random_quote(0))
        traffic = rng.randint(1, 5) if rng.random() < 0.55 else rng.randint(6, 14)
        for tick in sorted(rng.sample(range(1, starts[-1]), traffic)):
            user = rng.choice("AB")
            add(tick, user, None if rng.random() < 0.23 else random_quote(tick))
    else:
        current = Quote(tuple(rng.choice((13, 16, 19, 20)) if owns == owner else 0
                              for owns in owners), 0, 4, final)
        desired = Quote(tuple(rng.randint(13, 20) if owns == owner else rng.randint(0, 3)
                              for owns in owners), rng.randint(0, 2), 0, final)
        add(0, owner, current)
        add(0, peer, desired)
        if decision_tick > 2 and rng.random() < 0.24:
            add(rng.randint(1, decision_tick - 1), peer, desired)
        add(decision_tick, owner, None)
        effective_release = first_possible_release + rng.randint(0, 2)
        short_probability = 0.88 if stratum == "short" else 0.75
        if rng.random() < short_probability:
            add(effective_release, owner, Quote(tuple(rng.choice((0, 0, 1, 3))
                                                       for _ in starts),
                                                 rng.randint(1, 4), 0,
                                                 effective_release + latency + rng.randint(0, 1)))
        if mode == "stale":
            change = decision_tick + latency + 1
            replacement = Quote(tuple(rng.choice((0, 2, 5, 17, 20)) for _ in starts),
                                rng.randint(0, 3), rng.randint(0, 3), final)
            add(change, peer, replacement)
            if stratum in {"costly_stale", "mixed"}:
                add(change + 1, peer, random_quote(change + 1))
        if stratum == "mixed":
            # A second potential transfer direction and timing overlap unseen in development.
            tick = max(effective_release + 1, starts[0] - rng.randint(0, 2))
            add(tick, peer, random_quote(tick))
            add(tick + rng.randint(1, 3), owner, random_quote(tick + 1))
        elif rng.random() < 0.32:
            add(starts[0] + rng.randint(1, 5), rng.choice("AB"), random_quote(starts[0]))

    versions = {}
    notices = []
    for (tick, user), new_quote in sorted(events.items()):
        if new_quote is not None:
            revision = versions[user][0] + 1 if user in versions else 0
            versions[user] = revision, new_quote
        revision, quote = versions[user]
        notices.append(Notice(tick, user, revision, render(quote, user, 1), quote))
    return Case(f"{seed}/{stratum}/{index:02d}", stratum, split, starts, owners, costs,
                latency, 20, tuple(notices))


def contracts(split):
    seeds, strata, count = SPLITS[split]
    for seed in seeds:
        for stratum in strata:
            for index in range(count):
                yield make_contract(seed, split, stratum, index)


def alternate_future(case, decision_tick):
    """Remove all notices beyond the shared public prefix."""
    return replace(case, name=case.name + "/alternate",
                   notices=tuple(notice for notice in case.notices if notice.tick <= decision_tick))
