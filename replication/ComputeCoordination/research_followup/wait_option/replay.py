"""Scoring oracle, observable snapshots, and independent clock replay."""
import importlib.util
from pathlib import Path
from types import FunctionType

CORE = Path(__file__).resolve().parents[2] / "core" / "causal" / "model.py"
spec = importlib.util.spec_from_file_location("causal_model", CORE)
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


def tasks(seeds):
    # Bind fresh seeds to the unmodified core generator in its own namespace.
    generate = FunctionType(core.async_tasks.__code__, {**vars(core), "SEEDS": seeds})
    yield from generate()


def public(task):
    benefit = task.value - task.exercise
    value_band = sum(benefit >= cut for cut in (1, 4, 9))
    return (value_band, int(task.primed), int(task.work >= 3),
            (task.fallback - 2) // 3, sum(task.horizon >= cut for cut in (12, 17)))


def snapshot(task, tick):
    revised = 0 <= task.revision <= tick
    cache = (task.primed and not revised) or (
        task.fallback + task.fallback_delay <= tick
        and (not revised or task.fallback >= task.revision)
    )
    auth = 0
    if 0 <= task.notice <= tick:
        slack = min(task.closes, task.horizon) - tick - task.work
        auth = 1 + sum(slack >= cut for cut in (0, 3, 6))
    return int(cache), int(revised), auth


def finish_for(task, stamps):
    if task.notice < 0 or task.value <= task.exercise:
        return None
    finish = None
    for obtained, received in stamps:
        end = max(received, task.notice) + task.work
        if end > min(task.closes, task.horizon):
            continue
        if obtained < task.revision <= end:
            continue
        if finish is None or end < finish:
            finish = end
    return finish


def outcome(task, added_tick, passive_finish):
    send = added_tick is not None and added_tick <= task.horizon and (
        passive_finish is None or added_tick <= passive_finish
    )
    finish = passive_finish
    if send:
        extra_finish = finish_for(task, ((added_tick, added_tick + task.early_delay),))
        if extra_finish is not None and (finish is None or extra_finish < finish):
            finish = extra_finish
    trade = finish is not None
    auth = task.opens >= 0
    revise = task.revision >= 0
    gain = (task.value - task.exercise) * trade
    packets = 2 + auth + revise + trade + 2 * send
    wire = 160 + 48 * auth + 48 * revise + 64 * trade + 160 * send
    return finish, gain, packets, wire, int(send)


def passive(task):
    stamps = [(task.fallback, task.fallback + task.fallback_delay)]
    if task.primed:
        stamps.append((0, 0))
    return finish_for(task, stamps)


def clock(task, planned_tick, *, through=22):
    """Advance actual messages, quote versions and commit in core order by tick."""
    cache = 0 if task.primed else None
    version = 0
    notified_closes = None
    pending = {}
    started = {}
    seen = set()
    finish = None
    sent = 0
    statuses = []
    for tick in range(through + 1):
        if task.revision == tick:
            version += 1
            cache = None
        if tick == task.fallback:
            pending.setdefault(tick + task.fallback_delay, []).append(version)
        if tick == task.notice:
            notified_closes = task.closes
        for quote_version in pending.pop(tick, ()):
            if quote_version == version:
                cache = version
        auth = 0
        if notified_closes is not None:
            slack = min(notified_closes, task.horizon) - tick - task.work
            auth = 1 + sum(slack >= cut for cut in (0, 3, 6))
        statuses.append((int(cache == version), int(version > 0), auth))
        if planned_tick == tick and finish is None and tick <= task.horizon:
            pending.setdefault(tick + task.early_delay, []).append(version)
            sent += 1
        if (finish is None and notified_closes is not None and cache == version
                and version not in seen and task.value > task.exercise
                and tick <= min(notified_closes, task.horizon)):
            seen.add(version)
            started[tick + task.work] = version
        if (started.get(tick) == version and finish is None and
                notified_closes is not None and task.opens <= tick <= min(notified_closes, task.horizon)):
            finish = tick
    trade = finish is not None
    auth = int(task.opens >= 0)
    revise = int(task.revision >= 0)
    gain = (task.value - task.exercise) * trade
    return (finish, gain, 2 + auth + revise + trade + 2 * sent,
            160 + 48 * auth + 48 * revise + 64 * trade + 160 * sent, sent), statuses
