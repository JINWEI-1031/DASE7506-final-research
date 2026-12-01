"""Frozen synthetic scenario families and private notice generation."""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict
from pathlib import Path

from language import Quote
from simulation import Case, Notice


STARTS = (6, 13, 20, 27)
CAP = 20


def state(values, maximum=0, keep=0, expiry=26):
    return Quote(tuple(values), maximum, keep, expiry)


BUSY = state((11, 12, 13, 14))
EMPTY = state((0, 0, 0, 0))
URGENT = state((16, 18, 19, 16), 2)
OPEN = state((0, 0, 0, 0), 4)

# Each family freezes a complete event sequence. Each event replaces that user's
# latest notice. A None event repeats it and grants no new transfer quota.
DEVELOPMENT = {
    "owner_release": (1, "AAAA", BUSY, URGENT, [(3, "A", OPEN)]),
    "owner_retains": (1, "AAAA", BUSY, URGENT, [(4, "A", state((7, 8, 9, 10), 4, 4))]),
    "one_unit_consent": (1, "AAAA", BUSY, URGENT, [(7, "A", state((0, 0, 0, 0), 1))]),
    "update_then_expiry": (1, "AAAA", BUSY, URGENT, [(7, "A", state((0, 0, 0, 0), 4, expiry=8))]),
    "receiver_triggers": (1, "AAAA", OPEN, EMPTY, [(8, "B", URGENT)]),
    "split_start": (1, "AABB", BUSY, EMPTY, [(7, "B", OPEN), (14, "A", URGENT)]),
    "repeat_empty": (1, "AAAA", BUSY, EMPTY, [(2, "A", None), (6, "A", None), (9, "A", None)]),
    "no_updates": (1, "AAAA", BUSY, EMPTY, []),
}

HOLDOUT = {
    "recipient_no_show": (1, "AAAA", BUSY, state((14, -1, 16, -1)), [(7, "A", OPEN)]),
    "sequential_receiver_need": (1, "AAAA", BUSY, EMPTY, [(3, "A", OPEN), (9, "B", URGENT)]),
    "retention_with_holes": (1, "AAAA", BUSY, URGENT,
                             [(7, "A", state((7, -1, 6, 4), 3, 2))]),
    "partial_with_deadline": (1, "AAAA", BUSY, URGENT,
                             [(8, "A", state((0, 3, 1, 2), 2, 1, 11)), (17, "A", None)]),
    "mixed_ownership_swap": (1, "ABAB", state((9, 18, 1, 14), 2), state((15, 2, 18, 0), 2),
                             [(7, "B", state((14, 1, 18, 0), 2))]),
    "rapid_reversal": (1, "AAAA", BUSY, URGENT,
                       [(7, "A", OPEN), (8, "A", state((15, 16, 17, 18), 0))]),
    "return_after_transfer": (1, "AAAA", BUSY, URGENT,
                              [(3, "A", OPEN), (12, "A", state((18, 18, 19, 19), 2)),
                               (14, "B", state((1, 0, 0, 0), 3))]),
    "authorization_after_start": (3, "AAAA", BUSY, URGENT,
                                  [(9, "A", state((0, 0, 0, 0), 4, expiry=17))]),
    "too_slow_for_near_slot": (3, "AAAA", BUSY, state((0, 18, 0, 0)), [(7, "A", OPEN)]),
    "shift_with_busy_channel": (1, "AAAA", BUSY, EMPTY,
                                [(2, "A", None), (4, "B", None), (5, "A", None),
                                 (7, "A", OPEN), (11, "B", URGENT)]),
    "no_change_available": (1, "AAAA", OPEN, EMPTY,
                            [(3, "A", None), (7, "A", None), (13, "B", None), (14, "A", None)]),
    "same_quote_new_document": (1, "AAAA", BUSY, URGENT,
                                [(6, "A", BUSY), (10, "A", BUSY), (14, "A", BUSY)]),
}


def render(quote, author, wording):
    values = ["unavailable" if value < 0 else str(value) for value in quote.values]
    if wording == 0:
        numbers = ", ".join(f"s{slot}={value}" for slot, value in enumerate(values, 1))
        return (f"{author}'s current reservation update. {numbers}. I can release up to "
                f"{quote.max_transfer} slots but need to keep at least {quote.keep} usable slots. "
                f"This permission is valid through tick {quote.expiry}.")
    if wording == 1:
        numbers = ". ".join(f"s{slot} is worth {value}" if value != "unavailable" else f"s{slot}: unavailable"
                            for slot, value in reversed(list(enumerate(values, 1))))
        return (f"Please follow this update from {author}. I can pass on {quote.max_transfer} at most, "
                f"valid up to tick {quote.expiry}. I must hold on to {quote.keep} usable times at least. "
                f"Current slot values are as follows. {numbers}.")
    numbers = "; ".join(f"s{slot}: {value}" for slot, value in enumerate(values, 1))
    return (f"For {author}, please supersede the old instruction. My permission expires after tick "
            f"{quote.expiry}. Minimum retained: {quote.keep} usable slots. Maximum transferable: "
            f"{quote.max_transfer} slots. Scheduling notes: {numbers}.")


def cases(split="dev", per_family=8):
    families = DEVELOPMENT if split == "dev" else HOLDOUT
    for family_index, (family, spec) in enumerate(families.items()):
        latency, owners, first_a, first_b, updates = spec
        for index in range(per_family):
            rng = random.Random((0 if split == "dev" else 100_000) + 1_000 * family_index + index)
            costs = tuple(rng.randint(1, 4) for _ in STARTS)
            starts = tuple(tick + rng.randrange(2) for tick in STARTS)
            notices = []
            last = {}
            for tick, author, quote in [(0, "A", first_a), (0, "B", first_b), *updates]:
                if quote is None:
                    revision, quote = last[author]
                else:
                    revision = last[author][0] + 1 if author in last else 0
                    last[author] = revision, quote
                wording = 0 if split == "dev" else 1 + (index + revision) % 2
                notices.append(Notice(tick, author, revision, render(quote, author, wording), quote))
            yield Case(f"{split}:{family}:{index:02d}", family, split, starts, tuple(owners),
                       costs, latency, CAP, tuple(notices))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--split", choices=("dev", "holdout"), required=True)
    cli.add_argument("--per-family", type=int, default=8)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(asdict(case)) + "\n" for case in cases(args.split, args.per_family)),
                        encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
