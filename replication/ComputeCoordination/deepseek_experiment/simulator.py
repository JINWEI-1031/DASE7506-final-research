"""Independent event scheduler and fixed scenario designs."""
from dataclasses import asdict, dataclass
from heapq import heappop, heappush
from itertools import product
from random import Random

SEEDS = tuple(range(75062001, 75062097))
ARMS = ("skip", "ask", "push")
PACKET_BYTES = {"query": 40, "quote": 120, "auth": 48, "revise": 48, "commit": 64}


@dataclass(frozen=True)
class Task:
    case: str
    cluster: int
    client: int
    origin: int
    fallback: int
    fallback_delay: int
    early_delay: int
    push_delay: int
    opens: int
    closes: int
    notice: int
    horizon: int
    work: int
    revision: int
    primed: bool
    value: int
    exercise: int


def crossed_tasks():
    for fallback_delay, early_delay, closes, value, primed, revision in product(
        (5, 1), (1, 5), (5, 11), (10, 0), (False, True), (-1, 2)
    ):
        case = (
            f"F{fallback_delay}E{early_delay}D{closes}V{value}"
            f"C{int(primed)}R{revision}"
        )
        yield Task(case, -1, 0, 0, 4, fallback_delay, early_delay, 1,
                   4, closes, 4, 14, 1, revision, primed, value, 1)


def boundary_tasks():
    for fallback_delay, closes, work in product(range(1, 9), range(4, 14), range(1, 5)):
        yield Task(f"F{fallback_delay}D{closes}W{work}", -2, 0, 0, 4,
                   fallback_delay, 1, 1, 4, closes, 4, 16, work, -1, False, 10, 1)


def async_tasks():
    for seed in SEEDS:
        world = Random(seed)
        load = world.randrange(5)
        for client in range(4):
            random = Random(world.getrandbits(64))
            origin = random.randrange(8)
            for index in range(16):
                origin += random.randrange(1, 10)
                opens = random.randrange(2, 16) if random.random() < 0.78 else -1
                closes = opens + random.randrange(10) if opens > 0 else -1
                notice = opens + random.randrange(5) if opens > 0 else -1
                revision = random.randrange(1, 18) if random.random() < 0.48 else -1
                yield Task(
                    f"{seed}-{client}-{index}", seed, client, origin,
                    random.randrange(2, 14), random.randrange(1, 8) + load,
                    random.randrange(1, 7) + load, random.randrange(1, 8) + load // 2,
                    opens, closes, notice, random.randrange(8, 23),
                    random.randrange(1, 5), revision, random.random() < 0.28,
                    random.choice((0, 0, 1, 2, 3, 5, 8, 13, 21)),
                    random.randrange(4),
                )


def execute(task, arm, *, trace=False):
    timestamp = 0
    cached_version = 0 if task.primed else None
    current_version = 0
    authorization_known = False
    started = set()
    completed = None
    events = []
    timeline = []
    packets = {kind: 0 for kind in PACKET_BYTES}

    def log(text, **kwargs):
        if trace:
            timeline.append({"time": timestamp + task.origin, "event": text, **kwargs})

    def send(kind, **kwargs):
        packets[kind] += 1
        log(kind, **kwargs)

    def schedule(at, priority, kind, version=-1):
        heappush(events, (at, priority, kind, version))

    schedule(task.fallback, 10, "fallback")
    if task.revision >= 0:
        schedule(task.revision, 0, "revise")
    if task.opens >= 0:
        schedule(task.opens, 10, "auth_send")
        schedule(task.notice, 20, "auth_receive")
    if arm != "skip":
        schedule(0, 10, arm)
    if task.primed:
        log("initial_cache", version=0)

    while events:
        timestamp, priority, kind, version = heappop(events)
        if kind == "revise":
            current_version += 1
            cached_version = None
            send("revise", version=current_version)
        elif kind == "auth_send":
            send("auth", closes=task.closes + task.origin)
        elif kind == "auth_receive":
            authorization_known = True
            log("authorization_received", closes=task.closes + task.origin)
        elif kind in ("fallback", "ask", "push"):
            if kind != "push":
                send("query", path=kind)
            delays = {"fallback": task.fallback_delay, "ask": task.early_delay,
                      "push": task.push_delay}
            send("quote", path=kind, version=current_version)
            schedule(timestamp + delays[kind], 20, "quote_" + kind, current_version)
        elif kind.startswith("quote_"):
            path = kind.removeprefix("quote_")
            if version == current_version:
                cached_version = version
                log("quote_received", path=path, version=version)
            else:
                log("quote_rejected_stale", path=path, version=version)
        elif kind == "validate":
            if (
                completed is None and version == current_version
                and task.opens <= timestamp <= min(task.closes, task.horizon)
            ):
                completed = timestamp
                send("commit", version=version)
            else:
                log("commit_rejected", version=version)

        event_phase = not events or events[0][0] != timestamp or events[0][1] >= 30
        if (
            priority < 30 and event_phase and completed is None
            and authorization_known and timestamp <= min(task.closes, task.horizon)
            and cached_version == current_version and current_version not in started
            and task.value > task.exercise
        ):
            started.add(current_version)
            log("start", version=current_version)
            schedule(timestamp + task.work, 30, "validate", current_version)

    return {
        "value": task.value if completed is not None else 0,
        "exercise": task.exercise if completed is not None else 0,
        "gain": task.value - task.exercise if completed is not None else 0,
        "finished": completed,
        "packets": packets,
        "total_packets": sum(packets.values()),
        "bytes": sum(PACKET_BYTES[kind] * count for kind, count in packets.items()),
        "timeline": timeline,
    }


def cases():
    yield from crossed_tasks()
    yield from boundary_tasks()
    yield from sorted(async_tasks(), key=lambda task: (task.cluster, task.origin, task.case))

