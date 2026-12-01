"""Discrete-event transport, allocation ledger, and online comparison policies."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

from .language import Parser, Quote, wire_quote


USERS = ("A", "B")
OTHER = {"A": "B", "B": "A"}
WIRE_CODES = {"A": "A", "B": "B", "coordinator": "C", "ledger": "L"}
POLICIES = (
    "targeted", "local_rebid", "full_rebid", "incremental_rebid", "leader_value_expiry",
    "placement_equivalence", "no_renegotiation", "budget_periodic", "target_no_partial",
    "target_no_refresh", "target_no_cache",
)


@dataclass(frozen=True)
class Notice:
    tick: int
    user: str
    revision: int
    text: str
    truth: Quote


@dataclass(frozen=True)
class Case:
    name: str
    family: str
    split: str
    starts: tuple[int, ...]
    initial_owners: tuple[str, ...]
    costs: tuple[int, ...]
    latency: int
    cap: int
    notices: tuple[Notice, ...]


@dataclass(frozen=True)
class Bid:
    user: str
    revision: int
    quote: Quote | None


@dataclass(frozen=True)
class Budget:
    messages: int = 24
    bytes: int = 3200
    message_cost: float = 0.10
    byte_cost: float = 0.0
    charge_public_revisions: bool = False


@dataclass(frozen=True)
class Outcome:
    assignments: tuple[str, ...]
    utility: dict[str, int]
    idle: int
    move_cost: int
    moves: int


def subsets(items, count):
    for size in range(min(len(items), count) + 1):
        yield from combinations(items, size)


def wire_bid(bid):
    return {"user": bid.user, "revision": bid.revision, "quote": wire_quote(bid.quote)}


class Ledger:
    def __init__(self, case):
        self.case = case
        self.owners = list(case.initial_owners)
        self.used = defaultdict(int)
        self.spent = 0
        self.moves = 0

    def can_commit(self, tick, slots, versions, current):
        if len(slots) != len(set(slots)) or any(
            not 0 <= slot < len(self.owners) or self.case.starts[slot] <= tick for slot in slots
        ):
            return False
        if any(user not in current or current[user].revision != versions.get(user) for user in USERS):
            return False
        for user in USERS:
            donor = current[user].truth
            outgoing = tuple(slot for slot in slots if self.owners[slot] == user)
            if not outgoing:
                continue
            if donor.expiry < tick or len(outgoing) > donor.max_transfer - self.used[user, versions[user]]:
                return False
            usable = sum(owner == user and starts > tick and donor.values[slot] != -1
                         for slot, (owner, starts) in enumerate(zip(self.owners, self.case.starts)))
            surrender = sum(donor.values[slot] != -1 for slot in outgoing)
            if usable - surrender < min(usable, donor.keep):
                return False
            receiver = current[OTHER[user]].truth
            if any(receiver.values[slot] == -1 for slot in outgoing):
                return False
        return True

    def commit(self, tick, slots, versions, current):
        if not self.can_commit(tick, slots, versions, current):
            return False
        for slot in slots:
            donor = self.owners[slot]
            self.used[donor, versions[donor]] += 1
            self.owners[slot] = OTHER[donor]
            self.spent += self.case.costs[slot]
            self.moves += 1
        return True


def choose(case, owners, used, tick, bids, *, indivisible=False):
    """Exact local rebid for the currently quoted values and consent."""
    if any(user not in bids or bids[user].quote is None for user in USERS):
        return ()
    choices = []
    for user in USERS:
        bid = bids[user]
        donor = bid.quote
        receiver = bids[OTHER[user]].quote
        if donor.expiry < tick:
            continue
        owned = [slot for slot, owner in enumerate(owners)
                 if owner == user and case.starts[slot] > tick]
        usable = sum(donor.values[slot] != -1 for slot in owned)
        remaining = min(len(owned), donor.max_transfer - used.get((user, bid.revision), 0))
        eligible = [slot for slot in owned if receiver.values[slot] >= 0]
        best = ()
        best_gain = 0
        for slots in subsets(eligible, remaining):
            if indivisible and len(slots) != len(owned):
                continue
            if sum(donor.values[slot] >= 0 for slot in slots) > max(0, usable - donor.keep):
                continue
            gain = sum(receiver.values[slot] - max(0, donor.values[slot]) - case.costs[slot]
                       for slot in slots)
            if gain > best_gain:
                best = slots
                best_gain = gain
        choices.extend(best)
    return tuple(sorted(choices))


class Run:
    def __init__(self, case: Case, policy: str, parser: Parser, budget: Budget):
        self.case = case
        self.policy = policy
        self.parser = parser
        self.budget = budget
        self.ledger = Ledger(case)
        self.current = {}
        self.local = {}
        self.revisions = {}
        self.cache = {}
        self.last_local = {}
        self.arrivals = defaultdict(list)
        self.trace = []
        self.totals = {party: {"messages": 0, "bytes": 0, "parses": 0, "parse_errors": 0,
                               "input_tokens": 0, "output_tokens": 0, "unknown_tokens": 0}
                       for party in (*USERS, "coordinator", "ledger")}
        self.messages = 0
        self.bytes = 0
        self.public_notices = 0
        self.public_bytes = 0
        self.rejected = 0
        self.denied_packets = 0
        self.gate_skips = 0
        self.cache_hits = 0
        self.stale_rounds = 0
        self.now = 0

    def log(self, event, **fields):
        self.trace.append({"tick": self.now, "event": event, **fields})

    def send(self, sender, receiver, kind, payload, action):
        size = len(json.dumps([WIRE_CODES[sender], WIRE_CODES[receiver], kind, payload],
                              separators=(",", ":")).encode("utf-8"))
        overhead = self.public_notices if self.budget.charge_public_revisions else 0
        overhead_bytes = self.public_bytes if self.budget.charge_public_revisions else 0
        if self.messages + overhead >= self.budget.messages or self.bytes + overhead_bytes + size > self.budget.bytes:
            self.denied_packets += 1
            self.log("budget_block", sender=sender, receiver=receiver, kind=kind, bytes=size)
            return False
        self.messages += 1
        self.bytes += size
        self.totals[sender]["messages"] += 1
        self.totals[sender]["bytes"] += size
        self.log("send", sender=sender, receiver=receiver, kind=kind, bytes=size, payload=payload)
        self.arrivals[self.now + self.case.latency].append((kind, sender, receiver, action))
        return True

    def ingest(self, notice):
        self.current[notice.user] = notice
        result = self.parser.parse(notice.text, len(self.case.starts), self.case.cap)
        tally = self.totals[notice.user]
        tally["parses"] += 1
        tally["parse_errors"] += int(bool(result.error))
        for name in ("input_tokens", "output_tokens"):
            tokens = getattr(result, name)
            if tokens is not None:
                tally[name] += tokens
        tally["unknown_tokens"] += int(result.backend != "rules" and
                                       (result.input_tokens is None or result.output_tokens is None))
        bid = Bid(notice.user, notice.revision, result.quote)
        self.local[notice.user] = bid
        self.revisions[notice.user] = notice.revision
        self.log("notice", user=notice.user, revision=notice.revision,
                 parse_ok=result.quote is not None, error=result.error)
        if notice.tick:
            size = len(json.dumps([notice.user, notice.revision], separators=(",", ":")).encode("utf-8"))
            self.public_notices += 1
            self.public_bytes += size
            self.log("public_revision", user=notice.user, revision=notice.revision, bytes=size)

    def run(self):
        notices = defaultdict(list)
        for notice in self.case.notices:
            notices[notice.tick].append(notice)
        utilities = dict.fromkeys(USERS, 0)
        idle = 0
        for tick in range(max(self.case.starts) + 4 * self.case.latency + 1):
            self.now = tick
            updates = notices.get(tick, ())
            for notice in updates:
                self.ingest(notice)
            for slot, starts in enumerate(self.case.starts):
                if starts != tick:
                    continue
                user = self.ledger.owners[slot]
                value = self.current[user].truth.values[slot]
                utilities[user] += max(0, value)
                idle += int(value <= 0)
                self.log("start", slot=slot, owner=user, occupied=value > 0)
            for kind, sender, receiver, action in self.arrivals.pop(tick, ()):
                self.log("receive", sender=sender, receiver=receiver, kind=kind)
                action()
            if tick < max(self.case.starts):
                self.trigger(updates)
        return Outcome(tuple(self.ledger.owners), utilities, idle, self.ledger.spent, self.ledger.moves)

    def trigger(self, updates):
        if self.policy == "no_renegotiation" or len(self.local) < 2 or self.now == 0:
            return
        if self.policy == "budget_periodic":
            if self.now and self.now % 6 == 0:
                self.full_round()
            return
        if not updates:
            return
        if self.policy == "full_rebid":
            self.full_round()
            return
        if self.policy in {"leader_value_expiry", "incremental_rebid"}:
            role = "A" if self.policy == "leader_value_expiry" else "coordinator"
            for notice in updates:
                self.push(role, self.local[notice.user])
            return
        for notice in updates:
            self.target(self.local[notice.user])

    def upper_bound(self, bid, tick):
        quote = bid.quote
        if quote is None:
            return False
        owned = [slot for slot, user in enumerate(self.ledger.owners)
                 if self.case.starts[slot] > tick and user == bid.user]
        usable = sum(quote.values[slot] >= 0 for slot in owned)
        can_send = (quote.expiry >= tick and
                    quote.max_transfer > self.ledger.used.get((bid.user, bid.revision), 0))
        if can_send and any(self.case.cap > max(0, quote.values[slot]) + self.case.costs[slot]
                            and (quote.values[slot] < 0 or usable > quote.keep) for slot in owned):
            return True
        return any(owner != bid.user and self.case.starts[slot] > tick
                   and quote.values[slot] > self.case.costs[slot]
                   for slot, owner in enumerate(self.ledger.owners))

    def target(self, updated):
        prior = self.last_local.get(updated.user)
        other = OTHER[updated.user]
        signature = (updated, self.revisions[other], tuple(self.ledger.owners))
        self.last_local[updated.user] = signature
        cached = self.cache.get(other)
        fresh = cached is not None and self.is_fresh(cached) and self.policy != "target_no_cache"
        if self.policy != "local_rebid":
            commit_tick = self.now + (1 if fresh else 3) * self.case.latency
            if (signature == prior) or not self.upper_bound(updated, commit_tick):
                self.gate_skips += 1
                self.log("gate_skip", user=updated.user, reason="repeat_or_no_margin")
                return
        action_role = "coordinator" if self.policy == "placement_equivalence" else updated.user
        if fresh or (self.policy == "target_no_refresh" and cached is not None):
            self.cache_hits += 1
            self.propose(action_role, {updated.user: updated, other: cached})
            return
        def answer():
            bid = self.local[other]
            self.send(other, updated.user, "direct_reply", wire_bid(bid),
                      lambda: decide(bid))

        def decide(bid):
            self.cache[other] = bid
            self.cache[updated.user] = updated
            self.propose(action_role, {updated.user: updated, other: bid})

        self.send(updated.user, other, "direct_query", wire_bid(updated), answer)

    def is_fresh(self, bid):
        return self.revisions[bid.user] == bid.revision

    def push(self, role, updated):
        def delivered():
            if not self.is_fresh(updated):
                return
            self.cache[updated.user] = updated
            other = OTHER[updated.user]
            cached = self.cache.get(other)
            if cached and self.is_fresh(cached):
                self.cache_hits += 1
                self.propose(role, {updated.user: updated, other: cached})
            else:
                self.query(role, other, lambda bid: pushed_reply(bid))

        def pushed_reply(bid):
            self.cache[bid.user] = bid
            self.propose(role, {updated.user: updated, bid.user: bid})

        if role == updated.user:
            delivered()
        else:
            self.send(updated.user, role, "bid_push", wire_bid(updated), delivered)

    def query(self, role, user, callback):
        def answer():
            bid = self.local[user]
            reply = lambda: callback(bid)
            if role == user:
                reply()
            else:
                self.send(user, role, "rebid_reply", wire_bid(bid), reply)

        if role == user:
            answer()
        else:
            self.send(role, user, "rebid_query", {}, answer)

    def full_round(self):
        bids = {}

        def collect(bid):
            bids[bid.user] = bid
            if len(bids) == len(USERS):
                self.propose("coordinator", bids)

        for user in USERS:
            self.query("coordinator", user, collect)

    def propose(self, role, bids):
        if self.policy != "target_no_refresh" and not all(self.is_fresh(bid) for bid in bids.values()):
            self.stale_rounds += 1
            self.log("stale_round", role=role)
            return
        arrival = self.now + self.case.latency
        slots = choose(self.case, self.ledger.owners, self.ledger.used, arrival, bids,
                       indivisible=self.policy == "target_no_partial")
        if not slots:
            return
        versions = {user: bids[user].revision for user in USERS}
        expected = {slot: self.ledger.owners[slot] for slot in slots}

        def commit():
            accepted = all(self.ledger.owners[slot] == owner for slot, owner in expected.items())
            accepted = accepted and self.ledger.commit(self.now, slots, versions, self.current)
            self.rejected += int(not accepted)
            self.log("commit", accepted=accepted, slots=list(slots), versions=versions, role=role)
            self.send("ledger", role, "receipt", {"accepted": accepted}, lambda: None)

        self.send(role, "ledger", "transfer_order", {"slots": slots, "versions": versions,
                                                     "expected": expected}, commit)
