"""Closed-form independent checker. No imports from the event scheduler."""
from itertools import chain


def check(task, intervention):
    active = [(0, None)] if task.revision < 0 else [
        (0, task.revision - 1), (task.revision, None)
    ]
    fixed_quotes = ((task.fallback, task.fallback + task.fallback_delay),)
    added = {
        "skip": (),
        "ask": ((0, task.early_delay),),
        "push": ((0, task.push_delay),),
    }
    cached = ((0, 0),) if task.primed else ()
    candidates = []
    if task.opens >= 0 and task.value > task.exercise:
        for first, last in active:
            allowed_until = min(task.horizon, task.closes, last if last is not None else task.closes)
            for captured_at, received_at in chain(fixed_quotes, added[intervention], cached):
                if captured_at >= first:
                    finish = max(received_at, task.notice, task.opens) + task.work
                    if finish <= allowed_until:
                        candidates.append(finish)
    finish = min(candidates) if candidates else None
    has_trade = finish is not None
    packets = (
        2 + (task.opens >= 0) + (task.revision >= 0) + has_trade
        + {"skip": 0, "ask": 2, "push": 1}[intervention]
    )
    wire_bytes = (
        160 + 48 * (task.opens >= 0) + 48 * (task.revision >= 0) + 64 * has_trade
        + {"skip": 0, "ask": 160, "push": 120}[intervention]
    )
    return finish, (task.value - task.exercise) * has_trade, packets, wire_bytes

