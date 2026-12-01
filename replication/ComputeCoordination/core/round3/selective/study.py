"""Freeze, run and independently score selective early inquiries."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import fmean

from contracts import HERE, MODE_RATES, PROJECT, SPLITS, alternate_future, contracts

sys.path.insert(0, str(PROJECT / "resource_robustness"))

from cache_audit import VersionPushRun
from evaluate import one_cpu
from language import Parser
from run import read_cases
from scoring import independent_score
from simulation import OTHER, Budget, wire_bid

TARIFFS = {
    "wide": Budget(28, 3000, 0.05, 0.0005),
    "tight": Budget(10, 1200, 0.35, 0.002, True),
}
FIXED = ("cold_rebid", "cold_filter", "always_inquire", "heuristic")
ARMS = (*FIXED, "selective")
TARGETS = ("net_value", "all_messages", "all_bytes")


@dataclass(frozen=True)
class PublicState:
    tick: int
    latency: int
    peer_revision_age: int
    distinct_updates: int
    active_owned: int
    deadline_gap: int
    exposed_value_cap: int
    remaining_cheap_capacity: int

    def features(self):
        horizon = (max(0, 8 - abs(self.deadline_gap - 2))) / 8
        cheap = self.remaining_cheap_capacity / 80
        age = min(8, self.peer_revision_age) / 8
        churn = min(5, self.distinct_updates) / 5
        return (1., self.tick / 20, self.latency / 3, self.active_owned / 4,
                horizon, self.exposed_value_cap / 80, cheap, age, churn,
                horizon * cheap, age * cheap, horizon * churn)

    def rule(self, penalty):
        return (self.exposed_value_cap + 0.2 * self.remaining_cheap_capacity
                + min(6, self.peer_revision_age) - penalty * self.distinct_updates)


class LiveInquiry(VersionPushRun):
    """Preserve the native protocol and add one cache-only optional exchange."""

    def __init__(self, case, arm, parser, budget, decision):
        super().__init__(case, "local_rebid" if arm == "cold_rebid" else "targeted", parser, budget)
        self.decision = decision
        self.revision_tick = {}
        self.opportunity = None
        self.asked = False

    def ingest(self, notice):
        changed = self.revisions.get(notice.user) != notice.revision
        if changed:
            self.revision_tick[notice.user] = self.now
        super().ingest(notice)
        if self.local[notice.user].quote != notice.truth:
            raise AssertionError("Common parser disagrees with frozen notice")

    def trigger(self, updates):
        super().trigger(updates)
        if self.now == 0 or self.opportunity is not None:
            return
        repeat_users = sorted({notice.user for notice in updates
                               if self.revision_tick[notice.user] < self.now})
        if not repeat_users:
            return
        initiator = repeat_users[0]
        peer = OTHER[initiator]
        future = [i for i, start in enumerate(self.case.starts) if start > self.now]
        owns = [i for i in future if self.ledger.owners[i] == initiator]
        earliest_reply = self.now + 2 * self.case.latency
        state = PublicState(
            tick=self.now,
            latency=self.case.latency,
            peer_revision_age=self.now - self.revision_tick[peer],
            distinct_updates=sum(self.revisions.values()),
            active_owned=len(owns),
            deadline_gap=self.case.starts[future[0]] - earliest_reply - self.case.latency,
            exposed_value_cap=sum(max(0, self.case.cap - self.case.costs[i]) for i in owns
                                  if earliest_reply + self.case.latency < self.case.starts[i]
                                  <= earliest_reply + 4 * self.case.latency + 2),
            remaining_cheap_capacity=sum(max(0, self.case.cap - self.case.costs[i]) for i in owns
                                         if self.case.starts[i] > earliest_reply + self.case.latency),
        )
        self.opportunity = state
        self.asked = bool(self.decision(state))
        self.log("early_decision", action=self.asked, initiator=initiator, public=asdict(state))
        if self.asked:
            self.inquire(initiator, peer)

    def inquire(self, initiator, peer):
        outgoing = self.local[initiator]

        def receive_request():
            self.sync(outgoing)
            reply = self.local[peer]

            def receive_reply():
                fresh = self.is_fresh(reply)
                self.log("early_reply_arrived", fresh=fresh, user=peer, revision=reply.revision)
                self.sync(reply)

            self.send(peer, initiator, "early_reply", wire_bid(reply), receive_reply)

        if self.send(initiator, peer, "early_request", wire_bid(outgoing), receive_request):
            self.announced_versions[initiator] = outgoing.revision


def run_case(case, arm, parser, budget, decision):
    run = LiveInquiry(case, arm, parser, budget, decision)
    outcome = run.run()
    result = independent_score(case, run.trace, budget)
    if (result["assignment"] != "".join(outcome.assignments)
            or result["net_value"] != sum(outcome.utility.values()) - outcome.move_cost
            or (result["messages"], result["bytes"]) != (run.messages, run.bytes)
            or result["locked_moves"] or result["locked_attempts"]):
        raise AssertionError((case.name, arm, result))
    traffic = result.pop("wire_by_party")
    priced = result.pop("cost_with_public_notices")
    del result["ledger_cost"]
    inquiries = [e for e in run.trace if e["event"] == "send" and e["kind"] == "early_request"]
    replies = [e for e in run.trace if e["event"] == "send" and e["kind"] == "early_reply"]
    arrives = [e for e in run.trace if e["event"] == "early_reply_arrived"]
    if len(inquiries) > int(run.asked) or len(replies) > len(inquiries) or len(arrives) != len(replies):
        raise AssertionError("Incomplete or extra early inquiry")
    if replies and not (replies[0]["tick"] - inquiries[0]["tick"]
                        == arrives[0]["tick"] - replies[0]["tick"] == case.latency):
        raise AssertionError("Early round used a shortcut")
    if arrives:
        arrival = arrives[0]
        peer_revisions = (n.revision for n in case.notices
                          if n.user == arrival["user"] and n.tick <= arrival["tick"])
        if arrival["fresh"] != (max(peer_revisions) == arrival["revision"]):
            raise AssertionError("Early quote freshness differs from public version")
    result.update(
        all_bytes=result["bytes"] + result["public_bytes"],
        full_traffic_cost=priced,
        priced_value=result["net_value"] - priced,
        budget_blocks=run.denied_packets,
        stale_rounds=run.stale_rounds,
        inquiry=int(run.asked),
        early_requests=len(inquiries),
        early_replies=len(replies),
        early_stale=sum(not e["fresh"] for e in arrives),
    )
    for party in ("A", "B", "ledger"):
        for field in ("bytes", "messages"):
            result[f"sent_{field}_{party}"] = traffic.get(party, {}).get(field, 0)
    return run, result


def dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def ridge(examples, target_index):
    width = len(examples[0][0])
    matrix = [[0.0] * (width + 1) for _ in range(width)]
    for features, targets in examples:
        for i, value in enumerate(features):
            for j, other in enumerate(features):
                matrix[i][j] += value * other
            matrix[i][-1] += value * targets[target_index]
    for i in range(1, width):
        matrix[i][i] += 4.0
    for col in range(width):
        pivot = max(range(col, width), key=lambda row: abs(matrix[row][col]))
        matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        row = [x / matrix[col][col] for x in matrix[col]]
        matrix[col] = row
        for i in range(width):
            if i != col:
                matrix[i] = [x - matrix[i][col] * y for x, y in zip(matrix[i], row)]
    return [row[-1] for row in matrix]


def fit_policy(fit_rows, budget):
    triples = [(s, a, b) for s, a, b in fit_rows if s is not None]
    examples = [(s.features(), [a[k] - b[k] for k in TARGETS]) for s, a, b in triples]
    coefficients = [ridge(examples, i) for i in range(len(TARGETS))]
    # All thresholds, including the endpoint choices, compete on the fit split only.
    options = [(penalty, threshold) for penalty in (0, 3, 8, 16)
               for threshold in (-1000, *range(0, 101, 2), 1000)]
    def heuristic_value(option):
        penalty, threshold = option
        return fmean(a["priced_value"] - b["priced_value"] if s.rule(penalty) > threshold else 0
                     for s, a, b in triples)
    penalty, threshold = max(options, key=heuristic_value)
    return dict(coefficients=coefficients, penalty=penalty, threshold=threshold,
                fit_opportunities=len(triples), packet_price=budget.message_cost,
                byte_price=budget.byte_cost)


def choose(arm, fit):
    if arm.startswith("cold"):
        return lambda state: False
    if arm == "always_inquire":
        return lambda state: True
    if arm == "heuristic":
        return lambda state: state.rule(fit["penalty"]) > fit["threshold"]

    def economic_gain(state):
        inputs = state.features()
        tasks, packets, bytes_ = (dot(weights, inputs) for weights in fit["coefficients"])
        return tasks > packets * fit["packet_price"] + bytes_ * fit["byte_price"]

    return economic_gain


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def source_lock():
    files = [HERE / name for name in ("PLAN.md", "study.py", "contracts.py", "reports.py")]
    files.extend(PROJECT / "resource" / name for name in
                 ("cache_audit.py", "simulation.py", "scoring.py", "run.py", "scenarios.py", "language.py"))
    files.append(PROJECT / "resource_robustness" / "evaluate.py")
    return {p.relative_to(PROJECT).as_posix(): hash_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
            for p in files}


def gzip_write(path):
    raw = gzip.GzipFile(filename="", fileobj=path.open("wb"), mode="wb", mtime=0)
    return io.TextIOWrapper(raw, encoding="utf-8", newline="")


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")


def freeze(folder):
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "freeze.json").exists():
        raise FileExistsError("Use an empty freeze directory")
    record = dict(sources=source_lock(), tariffs={k: asdict(v) for k, v in TARIFFS.items()},
                  mode_rates=MODE_RATES, splits={})
    for split in SPLITS:
        path = folder / (split + ".jsonl.gz")
        digest = hashlib.sha256()
        n = 0
        with gzip_write(path) as stream:
            for case in contracts(split):
                line = json.dumps(asdict(case), separators=(",", ":")) + "\n"
                stream.write(line)
                digest.update(line.encode())
                n += 1
        record["splits"][split] = dict(contracts=n, sha256=digest.hexdigest())
    write_json(folder / "freeze.json", record)
    print("Frozen", {k: v["contracts"] for k, v in record["splits"].items()}, flush=True)


def read_frozen(folder, split, decoded_path):
    record = json.loads((folder / "freeze.json").read_text(encoding="utf-8"))
    if (record["sources"] != source_lock()
            or record["tariffs"] != {k: asdict(v) for k, v in TARIFFS.items()}):
        raise AssertionError("Frozen implementation or tariff was modified")
    raw = gzip.decompress((folder / (split + ".jsonl.gz")).read_bytes())
    if hash_bytes(raw) != record["splits"][split]["sha256"]:
        raise AssertionError("Frozen contracts were modified")
    decoded_path.write_bytes(raw)
    cases = list(read_cases(decoded_path))
    decoded_path.unlink()
    if len({c.name for c in cases}) != len(cases) or len(cases) != record["splits"][split]["contracts"]:
        raise AssertionError("Incorrect split membership")
    return cases


def evaluate(data, output):
    from reports import report

    output.mkdir(parents=True, exist_ok=True)
    parser = Parser()
    fitted = {}
    comparator = {}
    audit = {}
    accounts = {"fit": [], "select": [], "test": []}
    for split in accounts:
        cases = read_frozen(data, split, output / "_decoded.jsonl")
        for label, budget in TARIFFS.items():
            fit_rows = []
            label_rows = []
            arms = ("cold_filter", "always_inquire") if split == "fit" else ARMS
            for case in cases:
                rows = {}
                runs = {}
                for arm in arms:
                    decision = choose(arm, fitted.get(label))
                    run, row = run_case(case, arm, parser, budget, decision)
                    rows[arm] = row
                    runs[arm] = run
                states = {r.opportunity for k, r in runs.items() if k != "cold_rebid"}
                if len(states) != 1:
                    raise AssertionError("Information differed before randomized action")
                state, = states
                state_values = asdict(state) if state else dict.fromkeys(PublicState.__dataclass_fields__, "")
                if split == "fit":
                    fit_rows.append((state, rows["always_inquire"], rows["cold_filter"]))
                else:
                    for k in ("heuristic", "selective"):
                        used = "always_inquire" if rows[k]["inquiry"] else "cold_filter"
                        if rows[k] != rows[used] or runs[k].trace != runs[used].trace:
                            raise AssertionError("Selected policy did not match the priced action")
                if split == "test" and state and label not in audit:
                    alternate = alternate_future(case, state.tick)
                    if len(alternate.notices) < len(case.notices):
                        alt, alt_row = run_case(alternate, "selective", parser, budget,
                                                choose("selective", fitted[label]))
                        original = runs["selective"]
                        prefix = [e for e in original.trace if e["tick"] <= state.tick]
                        if prefix != [e for e in alt.trace if e["tick"] <= state.tick]:
                            raise AssertionError("Future leaked into the policy")
                        if alt_row["net_value"] != rows["selective"]["net_value"]:
                            audit[label] = dict(case=case.name, tick=state.tick, prefix=prefix,
                                                scored_future=rows["selective"], alternate=alt_row)
                for arm, row in rows.items():
                    label_rows.append(dict(case=case.name, seed=int(case.name.split("/")[0]),
                                           stratum=case.family, budget=label, arm=arm, **state_values, **row))
            accounts[split].extend(label_rows)
            if split == "fit":
                fitted[label] = fit_policy(fit_rows, budget)
            if split == "select":
                means = {arm: fmean(r["priced_value"] for r in label_rows if r["arm"] == arm)
                         for arm in FIXED}
                comparator[label] = dict(arm=max(means, key=means.get), fixed_arm_dev_means=means)
            print(split, label, len(cases), "contracts", flush=True)
    if set(audit) != set(TARIFFS):
        raise AssertionError("Missing distinct futures with identical inquiry decision prefix")
    write_json(output / "policy.json", dict(fit=fitted, comparator=comparator))
    write_json(output / "audit_prefix.json", audit)
    for split, rows in accounts.items():
        with gzip_write(output / f"{split}_paired.csv.gz") as stream:
            writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    report(output, accounts["test"], comparator)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("freeze", "evaluate"))
    cli.add_argument("--data", type=Path, default=HERE / "data")
    cli.add_argument("--out", type=Path, default=HERE / "results")
    args = cli.parse_args()
    print("Logical CPU", one_cpu(), flush=True)
    if args.mode == "freeze":
        freeze(args.data)
    else:
        evaluate(args.data, args.out)
