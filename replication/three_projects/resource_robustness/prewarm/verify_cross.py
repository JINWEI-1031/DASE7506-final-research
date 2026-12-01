"""Independent replay of paid initial cache exchanges. Compare row metrics to the primary implementation."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from evaluate import LABELS, POLICIES, one_cpu
from cache_audit import VersionPushRun
from language import Parser
from run import REGIMES, read_cases
from scoring import independent_score
from simulation import OTHER, Run, wire_bid


def inputs(path):
    raw = gzip.decompress(path.read_bytes())
    with tempfile.TemporaryDirectory() as folder:
        local = Path(folder) / "cases.jsonl"
        local.write_bytes(raw)
        cases = list(read_cases(local))
    return cases, hashlib.sha256(raw).hexdigest()


class IngestPublishedRun(VersionPushRun):
    """Publish each starting bid independently at notice ingestion, before the standard trigger."""
    def __init__(self, *args, packet_kind):
        super().__init__(*args)
        self.packet_kind = packet_kind
        self.initial_receipts = []

    def ingest(self, notice):
        super().ingest(notice)
        if self.now != 0:
            return
        bid = self.local[notice.user]

        def receive():
            current = self.revisions[bid.user] == bid.revision
            if current:
                self.cache[bid.user] = bid
            self.initial_receipts.append((self.now, bid.user, current))

        if not Run.send(self, bid.user, OTHER[bid.user], self.packet_kind, wire_bid(bid), receive):
            raise AssertionError("Each initial bid must be paid and admitted")


def check(data, rows_path, kind, out):
    one_cpu()
    cases, digest = inputs(data)
    manifest = json.loads((data.parent / "freeze.json").read_text(encoding="utf-8"))
    if manifest["contracts_sha256"] != digest or len(cases) != manifest["contracts"]:
        raise ValueError("Frozen contract digest or number differs")
    with rows_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    labels = {r["regime"] for r in rows}
    if labels != set(LABELS):
        raise ValueError("Missing budget regime")
    lookup = {(r["case"], r["regime"], r["arm"]): r for r in rows}
    if len(lookup) != len(rows) or len(rows) != len(cases)*len(labels)*4:
        raise AssertionError("Incomplete or duplicated factorial design")
    parser = Parser()
    totals = Counter()
    for c in cases:
        at_delivery = {n.user:n.revision for n in c.notices if n.tick <= c.latency}
        initial = {n.user:n.revision for n in c.notices if n.tick == 0}
        expected = sorted((c.latency, user, rev == at_delivery[user]) for user, rev in initial.items())
        for label in sorted(labels):
            for policy in POLICIES:
                for mode in ("cold", "warm"):
                    row = lookup.pop((c.name, label, mode + "_" + policy))
                    assert row["seed"] == c.name.split("/")[0] and row["family"] == c.family
                    if mode == "warm":
                        engine = IngestPublishedRun(c, policy, parser, REGIMES[label], packet_kind=kind)
                    else:
                        engine = VersionPushRun(c, policy, parser, REGIMES[label])
                    engine.run()
                    m = independent_score(c, engine.trace, REGIMES[label])
                    sent = [e for e in engine.trace if e["event"] == "send" and e["tick"] == 0]
                    if len(sent) != (2 if mode=="warm" else 0):
                        raise AssertionError("Unexpected initial packet count")
                    if mode == "warm":
                        assert sorted(engine.initial_receipts) == expected
                        assert all(e["receiver"] == OTHER[e["sender"]] and e["kind"] == kind for e in sent)
                        totals["warm_initial_paid_packets"] += len(sent)
                        totals["warm_initial_bytes"] += sum(e["bytes"] for e in sent)
                        totals["warm_initial_deliveries_fresh"] += sum(fresh for tick, user, fresh in expected)
                        totals["warm_initial_deliveries_stale"] += sum(not fresh for tick, user, fresh in expected)
                    receipts = expected if mode == "warm" else ()
                    m.update(initial_packets=len(sent), initial_bytes=sum(e["bytes"] for e in sent),
                             combined_bytes=m["bytes"]+m["public_bytes"], budget_blocks=engine.denied_packets,
                             initial_stale=sum(not fresh for tick, user, fresh in receipts),
                             initial_stale_tick1=sum(tick == 1 and not fresh for tick, user, fresh in receipts),
                             priced_net=m["net_value"]-REGIMES[label].message_cost * m["messages"])
                    for field in row.keys() - {"case", "seed", "family", "regime", "arm"}:
                        if float(m[field]) != float(row[field]):
                            raise AssertionError((c.name, label, policy, mode, field, m[field], row[field]))
                        totals["individual_field_checks"] += 1
                    totals["verified_arms"] += 1
    if lookup:
        raise AssertionError("Unexpected saved rows")
    summary = dict(contracts=len(cases), sha256=digest, packet_kind=kind,
                   metrics=sorted(rows[0].keys() - {"case", "seed", "family", "regime", "arm"}),
                   **totals)
    out.write_text(json.dumps(summary, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, required=True)
    cli.add_argument("--rows", type=Path, required=True)
    cli.add_argument("--kind", required=True)
    cli.add_argument("--out", type=Path, required=True)
    opts = cli.parse_args()
    check(opts.data, opts.rows, opts.kind, opts.out)
