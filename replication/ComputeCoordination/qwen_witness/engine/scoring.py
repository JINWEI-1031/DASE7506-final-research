"""Independent replay and an authorization-constrained offline upper bound."""

from __future__ import annotations

import json
from collections import defaultdict, deque
from itertools import combinations


USERS = ("A", "B")


def transition(case, tick, owners, used, selected, live):
    """Return the new allocation and quota counters, or None for an illegal action."""
    if not selected or any(case.starts[index] <= tick for index in selected):
        return None
    next_owners = list(owners)
    next_used = list(used)
    for side, user in enumerate(USERS):
        own, other = live[user], live[USERS[1 - side]]
        moved = set(index for index in selected if owners[index] == user)
        if not moved:
            continue
        if tick > own.expiry or used[side] + len(moved) > own.max_transfer:
            return None
        if any(other.values[index] < 0 for index in moved):
            return None
        usable = {index for index, start in enumerate(case.starts)
                  if start > tick and owners[index] == user and own.values[index] >= 0}
        if len(usable - moved) < min(len(usable), own.keep):
            return None
        next_used[side] += len(moved)
        for index in moved:
            next_owners[index] = USERS[1 - side]
    return tuple(next_owners), tuple(next_used)


def independent_score(case, trace, budget, *, order_delivery=None):
    owners = tuple(case.initial_owners)
    current = {}
    used = (0, 0)
    value = dict.fromkeys(USERS, 0)
    baseline = dict.fromkeys(USERS, 0)
    initial_holder_loss = dict.fromkeys(USERS, 0)
    move_count = cost = idle = rejected = locked_attempts = locked_moves = 0
    public_notices = public_bytes = 0
    starts = set()
    commits = []
    traffic = defaultdict(lambda: {"messages": 0, "bytes": 0})
    codes = {"A": "A", "B": "B", "coordinator": "C", "ledger": "L"}
    notices = iter(case.notices)
    upcoming = next(notices, None)
    previous_tick = -1

    for event in trace:
        tick = event["tick"]
        if previous_tick > tick:
            raise AssertionError("trace events are out of order")
        previous_tick = tick
        while upcoming is not None and upcoming.tick <= tick:
            past = current.get(upcoming.user)
            if past is None or past.revision != upcoming.revision:
                used = tuple(0 if user == upcoming.user else used[side] for side, user in enumerate(USERS))
            current[upcoming.user] = upcoming
            upcoming = next(notices, None)
        if event["event"] == "send":
            sender = event["sender"]
            size = len(json.dumps([codes[sender], codes[event["receiver"]], event["kind"], event["payload"]],
                                  separators=(",", ":")).encode("utf-8"))
            if size != event["bytes"]:
                raise AssertionError("wire length mismatch")
            traffic[sender]["messages"] += 1
            traffic[sender]["bytes"] += size
            if event["kind"] == "transfer_order":
                arrival = tick + case.latency if order_delivery is None else order_delivery(event)
                commits.append((arrival, event["payload"]))
            if budget.charge_public_revisions and (
                    sum(tally["messages"] for tally in traffic.values()) + public_notices > budget.messages
                    or sum(tally["bytes"] for tally in traffic.values()) + public_bytes > budget.bytes):
                raise AssertionError("allocation packet exceeded metered revision budget")
        if event["event"] == "public_revision":
            size = len(json.dumps([event["user"], event["revision"]], separators=(",", ":")).encode("utf-8"))
            if size != event["bytes"] or event["revision"] != current[event["user"]].revision:
                raise AssertionError("public notification differs from current revision")
            public_notices += 1
            public_bytes += size
        if event["event"] == "commit":
            if not commits:
                raise AssertionError("commit lacks transfer order")
            arrival, order = commits.pop(0)
            slots = event["slots"]
            if arrival != tick or list(order["slots"]) != slots or order["versions"] != event["versions"]:
                raise AssertionError("commit does not match the delivered order")
            locked = sum(case.starts[index] <= tick for index in slots)
            locked_attempts += locked
            history_correct = all(owners[int(index)] == expected for index, expected in order["expected"].items())
            versions_correct = all(current[user].revision == event["versions"][user] for user in USERS)
            distinct = len(set(slots)) == len(slots)
            candidate = transition(case, tick, owners, used, slots,
                                   {user: current[user].truth for user in USERS})
            legal = bool(history_correct and versions_correct and distinct and candidate is not None)
            if legal != event["accepted"]:
                raise AssertionError("ledger and independent verifier disagree")
            if legal:
                owners, used = candidate
                cost += sum(case.costs[index] for index in slots)
                move_count += len(slots)
                locked_moves += locked
            else:
                rejected += 1
        if event["event"] == "start":
            slot = event["slot"]
            user = owners[slot]
            if slot in starts or tick != case.starts[slot] or user != event["owner"]:
                raise AssertionError("start differs from replayed ledger")
            starts.add(slot)
            realized = max(0, current[user].truth.values[slot])
            initial_user = case.initial_owners[slot]
            initial = max(0, current[initial_user].truth.values[slot])
            if (realized > 0) != event["occupied"]:
                raise AssertionError("execution evidence differs from replay")
            value[user] += realized
            baseline[initial_user] += initial
            initial_holder_loss[initial_user] += initial if initial_user != user else 0
            idle += int(realized == 0)

    if len(starts) != len(case.starts) or commits:
        raise AssertionError("trace is missing starts or transfer order receipts")
    messages = sum(record["messages"] for record in traffic.values())
    bytes_ = sum(record["bytes"] for record in traffic.values())
    if messages > budget.messages or bytes_ > budget.bytes:
        raise AssertionError("traffic exceeds configured budget")
    if public_notices != sum(notice.tick > 0 for notice in case.notices):
        raise AssertionError("trace omits public notifications")
    gross = sum(value.values())
    return {
        "gross_value": gross, "handoff_cost": cost, "net_value": gross - cost,
        "messages": messages, "bytes": bytes_, "rejected_transfers": rejected,
        "public_notices": public_notices, "public_bytes": public_bytes, "all_messages": messages + public_notices,
        "initial_holder_loss": sum(initial_holder_loss.values()),
        "worst_user_value": min(value.values()), "locked_attempts": locked_attempts,
        "locked_moves": locked_moves, "moves": move_count, "idle_slots": idle,
        "value_A": value["A"], "value_B": value["B"],
        "baseline_A": baseline["A"], "baseline_B": baseline["B"],
        "holder_loss_A": initial_holder_loss["A"], "holder_loss_B": initial_holder_loss["B"],
        "wire_by_party": dict(traffic), "assignment": "".join(owners),
        "ledger_cost": messages * budget.message_cost + bytes_ * budget.byte_cost,
        "cost_with_public_notices": (messages + public_notices) * budget.message_cost
                                    + (bytes_ + public_bytes) * budget.byte_cost,
    }


def offline_bound(case):
    """Clairvoyant exhaustive DP with zero coordination latency/traffic.

    Between notices and starts, only future consent can expire. A legal action
    between these epochs can move earlier with no payoff or feasibility penalty.
    Closure includes every number of sequential legal batches at an epoch.
    """
    epochs = defaultdict(list)
    for notice in case.notices:
        epochs[notice.tick].append(notice)
    for tick in case.starts:
        epochs[tick]
    values = {(tuple(case.initial_owners), (0, 0)): 0}
    live = {}
    revisions = {}
    for tick, events in sorted(epochs.items()):
        renew = set()
        for event in events:
            if revisions.get(event.user) != event.revision:
                renew.add(event.user)
            revisions[event.user] = event.revision
            live[event.user] = event.truth
        fixed = tuple(index for index, start in enumerate(case.starts) if start == tick)
        future = tuple(index for index, start in enumerate(case.starts) if start > tick)
        next_values = {}
        for (assign, used), score in values.items():
            key = (assign, tuple(0 if user in renew else used[i] for i, user in enumerate(USERS)))
            realized = score + sum(max(0, live[assign[index]].values[index]) for index in fixed)
            next_values[key] = max(next_values.get(key, float("-inf")), realized)
        values = next_values
        possible = [(slots, sum(case.costs[index] for index in slots))
                    for size in range(1, len(future) + 1) for slots in combinations(future, size)]
        pending = deque(values)
        while pending:
            key = pending.popleft()
            assign, used = key
            for slots, price in possible:
                result = transition(case, tick, assign, used, slots, live)
                score = values[key] - price
                if result is not None and score > values.get(result, float("-inf")):
                    values[result] = score
                    pending.append(result)
    return max(values.values())
