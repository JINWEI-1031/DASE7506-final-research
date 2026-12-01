"""Post-holdout audit with proactive, directly metered peer cache updates."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from statistics import fmean

from language import Parser
from run import REGIMES, compare, csv_rows, read_cases, require_freeze, verify
from scoring import independent_score, offline_bound
from simulation import OTHER, Run, wire_bid


class VersionPushRun(Run):
    """Same local optimizers plus a common versioned publication rule."""

    def __init__(self, case, policy, parser, budget):
        super().__init__(case, policy, parser, budget)
        self.announced_versions = {}

    def sync(self, bid):
        if self.is_fresh(bid):
            self.cache[bid.user] = bid
            self.log("cache_sync", user=bid.user, revision=bid.revision)

    def send(self, sender, receiver, kind, payload, action):
        if kind != "direct_query":
            return super().send(sender, receiver, kind, payload, action)
        bid = self.local[sender]

        def deliver_with_quote():
            self.sync(bid)
            action()

        sent = super().send(sender, receiver, kind, payload, deliver_with_quote)
        if sent:
            self.announced_versions[sender] = bid.revision
        return sent

    def trigger(self, updates):
        if self.now == 0:
            self.announced_versions.update(self.revisions)
            return
        super().trigger(updates)
        for notice in updates:
            if self.announced_versions.get(notice.user) == notice.revision:
                continue
            bid = self.local[notice.user]
            if self.send(bid.user, OTHER[bid.user], "cache_push", wire_bid(bid),
                         lambda published=bid: self.sync(published)):
                self.announced_versions[bid.user] = bid.revision


def audit(dataset, output):
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    policies = ("targeted", "local_rebid")
    parser = Parser()
    with (output / "traces.jsonl").open("w", encoding="utf-8", newline="\n") as traces:
        for case in dataset:
            best = offline_bound(case)
            for regime, budget in REGIMES.items():
                for policy in policies:
                    run = VersionPushRun(case, policy, parser, budget)
                    outcome = run.run()
                    view = independent_score(case, run.trace, budget)
                    if view["assignment"] != "".join(outcome.assignments) or view["net_value"] > best:
                        raise AssertionError(f"audit differs from independent bounds: {case.name}")
                    del view["wire_by_party"]
                    rows.append({"case": case.name, "family": case.family, "policy": policy, "regime": regime,
                                 **view, "offline_upper_bound": best, "budget_blocks": run.denied_packets,
                                 "gate_skips": run.gate_skips, "cache_hits": run.cache_hits,
                                 "stale_rounds": run.stale_rounds,
                                 "direct_cache_pushes": sum(event.get("kind") == "cache_push" and
                                                            event["event"] == "send" for event in run.trace)})
                    record = {"case": case.name, "policy": policy, "regime": regime, "budgets": asdict(budget),
                              "events": run.trace}
                    traces.write(json.dumps(record, separators=(",", ":")) + "\n")
    csv_rows(output / "cases.csv", rows)
    csv_rows(output / "paired.csv", compare(rows))
    means = []
    for regime in REGIMES:
        for policy in policies:
            group = [row for row in rows if row["regime"] == regime and row["policy"] == policy]
            means.append({"regime": regime, "policy": policy,
                          **{name: fmean(row[name] for row in group) for name in
                             ("net_value", "messages", "bytes", "direct_cache_pushes", "rejected_transfers")}})
    csv_rows(output / "means.csv", means)
    verify(dataset, output)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", required=True, type=Path)
    cli.add_argument("--manifest", required=True, type=Path)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    require_freeze(args.manifest, args.data)
    audit(tuple(read_cases(args.data)), args.out)


if __name__ == "__main__":
    main()
