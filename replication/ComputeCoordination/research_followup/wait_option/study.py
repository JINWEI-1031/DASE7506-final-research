"""Freeze and evaluate one extra request under a timed coordination protocol."""
import argparse
import csv
import gzip
import hashlib
import io
import json
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from random import Random
from statistics import fmean

from replay import CORE, clock, core, outcome, passive, public, snapshot, tasks

HERE = Path(__file__).resolve().parent
LOCK = HERE / "freeze.json"
POLICY = HERE / "policy.json"
FIT = range(75062501, 75062757)
ENTRY = range(75062757, 75062885)
SELECT = range(75062885, 75062981)
TEST = range(75063001, 75063257)
TICK = range(21)
LATENCY = range(4)
BOOTSTRAP = 4000
COST = 35  # Hundredths of one utility unit per packet.
MINIMUM = 80
REFERENCES = ("passive", "earliest", "fixed", "precommit", "one_stage", "at_wait_tick")
ARMS = REFERENCES + ("adaptive", "shadow")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def config():
    sources = {f: digest(HERE / f) for f in ("PLAN.md", "study.py", "replay.py")}
    sources["core/causal/model.py"] = digest(CORE)
    return dict(sources=sources, fit=list(FIT), entry=list(ENTRY), select=list(SELECT),
                test=list(TEST), tick=list(TICK), latency=list(LATENCY), min_count=MINIMUM,
                cost_cents=COST, bootstrap_draws=BOOTSTRAP, bootstrap_seed=75067050)


def cents(result):
    return 100 * result[1] - COST * result[2]


def encode(values):
    return "".join(map(str, values))


def lookup(table, initial, status=()):
    for prefix in range(len(initial), -1, -1):
        key = encode(initial[:prefix] + status)
        if key in table:
            return table[key]
    return None


def collect(table, initial, status, advantages):
    for prefix in range(len(initial) + 1):
        cell = table[encode(initial[:prefix] + status)]
        cell[0] += 1
        for index, advantage in enumerate(advantages, start=1):
            cell[index] += advantage


def choice(sums):
    return max(range(len(sums)), key=sums.__getitem__)


def resolve(table, actions):
    return {key: actions[choice(sums[1:])] for key, sums in table.items() if sums[0] >= MINIMUM}


class Case:
    def __init__(self, task):
        self.task = task
        self.initial = public(task)
        self.passive = passive(task)
        self.reference = cents(outcome(task, None, self.passive))
        self.advantages = tuple(cents(outcome(task, tick, self.passive)) - self.reference for tick in TICK)

    def advantage(self, tick):
        return self.advantages[tick] if tick in TICK else 0

    def observe(self, tick):
        return snapshot(self.task, tick)


def late_time(late, initial, observe, tick, latency):
    return tick + latency if lookup(late[str(tick)], initial, observe(tick)) else None


def dispatch(arm, model, initial, observe, latency):
    if arm == "passive":
        return None
    if arm == "earliest":
        return 0
    if arm == "fixed":
        return model["fixed"]
    if arm == "precommit":
        return lookup(model["precommit"], initial)
    if arm == "one_stage":
        return late_time(model["late"], initial, observe, model["one_stage"], latency)
    tick = model["adaptive"]
    if arm == "at_wait_tick":
        return late_time(model["late"], initial, observe, tick, latency)
    action = lookup(model["entry"][str(tick)], initial)
    if action == "now":
        return latency
    if action == "wait":
        return late_time(model["late"], initial, observe, tick, latency)
    return None


def fit():
    late = {(latency, tick): defaultdict(lambda: [0, 0, 0])
            for latency in LATENCY for tick in TICK if tick + latency in TICK}
    shadow = {tick: defaultdict(Counter) for tick in TICK}
    for task in tasks(FIT):
        case = Case(task)
        for tick in TICK:
            status = case.observe(tick)
            for prefix in range(len(case.initial) + 1):
                shadow[tick][encode(case.initial[:prefix])][encode(status)] += 1
            for latency in LATENCY:
                if (latency, tick) in late:
                    collect(late[latency, tick], case.initial, status, (0, case.advantage(tick + latency)))
    shadow_tables = {str(tick): {key: sorted(counts.items()) for key, counts in cells.items()
                                 if sum(counts.values()) >= MINIMUM} for tick, cells in shadow.items()}
    models = {}
    entry_cases = [Case(task) for task in tasks(ENTRY)]
    select_cases = [Case(task) for task in tasks(SELECT)]
    for latency in LATENCY:
        valid = [tick for tick in TICK if (latency, tick) in late]
        waiting = [tick for tick in valid if tick > latency]
        later = {str(tick): resolve(late[latency, tick], (False, True)) for tick in valid}
        entry = {str(tick): defaultdict(lambda: [0, 0, 0, 0]) for tick in waiting}
        precommit_actions = (None,) + tuple(tick for tick in TICK if tick >= latency)
        precommit = defaultdict(lambda: [0] * (1 + len(precommit_actions)))
        for case in entry_cases:
            collect(precommit, case.initial, (), tuple(map(case.advantage, precommit_actions)))
            for tick in waiting:
                send = late_time(later, case.initial, case.observe, tick, latency)
                collect(entry[str(tick)], case.initial, (), (0, case.advantage(latency), case.advantage(send)))
        model = {"late": later, "precommit": resolve(precommit, precommit_actions),
                 "entry": {tick: resolve(table, ("skip", "now", "wait")) for tick, table in entry.items()}}
        model["fixed"] = max(TICK, key=lambda tick: sum(case.advantage(tick) for case in entry_cases))
        model["one_stage"] = max(valid, key=lambda tick: sum(
            case.advantage(late_time(later, case.initial, case.observe, tick, latency)) for case in select_cases))
        model["adaptive"] = max(waiting, key=lambda tick: validation("adaptive", {**model, "adaptive": tick},
                                                                      select_cases, latency))
        model["validation_cents"] = {arm: validation(arm, model, select_cases, latency) for arm in ARMS[:-1]}
        model["best"] = max(REFERENCES, key=model["validation_cents"].__getitem__)
        models[str(latency)] = model
    return {"models": models, "shadow": shadow_tables}


def validation(arm, model, cases, latency):
    return fmean(case.advantage(dispatch(arm, model, case.initial, case.observe, latency)) for case in cases)


def freeze():
    if LOCK.exists() or POLICY.exists():
        raise SystemExit("An experiment freeze or trained policy already exists.")
    policy = fit()
    POLICY.write_text(canonical(policy) + "\n", encoding="utf-8")
    LOCK.write_text(json.dumps({**config(), "frozen_policy": digest(POLICY)}, indent=2) + "\n", encoding="utf-8")


def shadow_status(tables, case, tick, rng):
    distribution = lookup(tables[str(tick)], case.initial)
    return tuple(map(int, rng.choices([signal for signal, _ in distribution],
                                     weights=[weight for _, weight in distribution])[0]))


def audit_prefix(case, statuses, model, latency):
    task = case.task
    tick = model["adaptive"]
    # Replace unrevealed data with an alternative valid suffix of the core model.
    changed = task
    if task.notice < 0 or task.notice > tick:
        changed = replace(changed, opens=-1, closes=-1, notice=-1) if task.notice >= 0 else replace(
            changed, opens=tick + 1, closes=tick + 6, notice=tick + 2)
    if task.revision < 0 or task.revision > tick:
        changed = replace(changed, revision=-1 if task.revision >= 0 else tick + 1)
    if task.fallback + task.fallback_delay > tick:
        changed = replace(changed, fallback_delay=task.fallback_delay + 1)
    changed = replace(changed, early_delay=task.early_delay + 1)
    _, alternate = clock(changed, None, through=tick)
    assert tuple(alternate) == tuple(statuses[:tick + 1]), task.case
    assert public(changed) == case.initial
    real = dispatch("adaptive", model, case.initial, statuses.__getitem__, latency)
    alter = dispatch("adaptive", model, public(changed), alternate.__getitem__, latency)
    assert real == alter


def intervals(groups, contrasts):
    rng = Random(75067050)
    clusters = sorted(groups)
    values = [[] for _ in contrasts]
    vectors = [tuple(groups[seed][a] - groups[seed][b] for a, b in contrasts) for seed in clusters]
    for _ in range(BOOTSTRAP):
        draws = rng.choices(vectors, k=len(vectors))
        for index, column in enumerate(zip(*draws)):
            values[index].append(fmean(column))
    return [tuple(sorted(series)[index] for index in (99, 3899)) for series in values]


def evaluate():
    expected = {**config(), "frozen_policy": digest(POLICY)}
    if json.loads(LOCK.read_text(encoding="utf-8")) != expected:
        raise SystemExit("Frozen inputs changed. Held-out replay refused.")
    fitted = json.loads(POLICY.read_text(encoding="utf-8"))
    cases = [Case(task) for task in tasks(TEST)]
    rng = Random(75067049)
    summaries = {}
    audits = Counter()
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    with (out / "pairs.csv.gz").open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
        with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(("case", "cluster", "latency", "arm", "planned_dispatch", "finished", "gain",
                             "packets", "bytes", "sent", "utility_cents", "adaptive_status", "shadow_status"))
            for latency in LATENCY:
                summaries[latency] = evaluate_latency(fitted, cases, latency, writer, rng, audits)
    (out / "summary.json").write_text(json.dumps({"clusters": len(TEST), "contracts": len(cases),
        "audits": audits, "latency": summaries}, indent=2) + "\n", encoding="utf-8")


def evaluate_latency(fitted, cases, latency, writer, rng, audits):
    model = fitted["models"][str(latency)]
    groups = defaultdict(Counter)
    totals = defaultdict(Counter)
    stages = Counter()
    for case in cases:
        task = case.task
        _, statuses = clock(task, None)
        assert tuple(case.observe(tick) for tick in TICK) == tuple(statuses[:len(TICK)])
        audits["full_passive_prefix"] += 1
        audit_prefix(case, statuses, model, latency)
        audits["altered_future_prefix"] += 1
        if latency == 0:
            for arm, tick in (("skip", None), ("ask", 0)):
                original = core.execute(task, arm)
                assert outcome(task, tick, case.passive)[:4] == (
                    original["finished"], original["gain"], original["total_packets"], original["bytes"])
                audits["unchanged_core"] += 1
        tick = model["adaptive"]
        observed = statuses[tick]
        shadow = shadow_status(fitted["shadow"], case, tick, rng)
        stages[lookup(model["entry"][str(tick)], case.initial)] += 1
        for arm in ARMS:
            observe = statuses.__getitem__ if arm != "shadow" else lambda at: shadow
            planned = dispatch(arm, model, case.initial, observe, latency)
            result = outcome(task, planned, case.passive)
            expected, _ = clock(task, planned)
            assert result == expected, (task.case, arm, planned, result, expected)
            audits["independent_clock"] += 1
            finish, gain, packets, wire, sent = result
            utility = cents(result)
            totals[arm].update({"net": utility / 100, "gain": gain, "completion": int(finish is not None),
                                "packets": packets, "bytes": wire, "sent": sent})
            groups[task.cluster][arm] += utility / (100 * 64)
            writer.writerow((task.case, task.cluster, latency, arm, planned, finish, gain,
                             packets, wire, sent, utility, encode(observed), encode(shadow)))
    contrasts = [("adaptive", arm) for arm in ARMS if arm != "adaptive"]
    contrast_ci = intervals(groups, contrasts)
    return {"fixed_tick": model["fixed"], "one_stage_tick": model["one_stage"],
            "adaptive_tick": model["adaptive"], "best_one_stage": model["best"],
            "adaptive_first_decisions": stages, "validation_cents": model["validation_cents"],
            "means": {arm: {key: total / len(cases) for key, total in stats.items()}
                      for arm, stats in totals.items()},
            "adaptive_minus": {arm: {"mean": fmean(cluster["adaptive"] - cluster[arm] for cluster in groups.values()),
                                     "ci95": limits}
                               for (_, arm), limits in zip(contrasts, contrast_ci)}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "evaluate"))
    args = parser.parse_args()
    {"freeze": freeze, "evaluate": evaluate}[args.mode]()
