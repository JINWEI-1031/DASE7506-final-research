"""Forensic re-accounting of the original equal-cache holdout on one logical CPU."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from dataclasses import asdict
from math import comb
from pathlib import Path
from statistics import fmean

HERE = Path(__file__).resolve().parent
RESOURCE = HERE.parent / "resource"
OUT = HERE / "results"
sys.path.insert(0, str(RESOURCE))
from cache_audit import VersionPushRun
from cpu_demo import pin_to_core
from language import Parser, request_key
from run import REGIMES, bootstrap, csv_rows, jsonl, read_cases, require_freeze
from scoring import independent_score


POLICIES = ("targeted", "local_rebid")
METRICS = ("messages", "all_messages", "all_input_inclusive_events", "bytes",
           "combined_bytes", "all_input_inclusive_bytes", "gross_value", "handoff_cost",
           "net_value", "moves", "idle_slots", "rejected_transfers", "locked_moves")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


def exact_sign(diffs):
    positive = sum(d > 0 for d in diffs)
    negative = sum(d < 0 for d in diffs)
    n = positive + negative
    # A sample containing only ties has no sign-test information.
    p = min(1.0, 2 * sum(comb(n, i) for i in range(min(positive, negative) + 1)) / 2**n) if n else None
    return dict(positive=positive, ties=len(diffs)-n, negative=negative,
                two_sided_exact_sign_p=p)


def audit_rules(cases):
    folder = RESOURCE / "results" / "cache_audit"
    archived = {(r["case"], r["regime"], r["policy"]):r for r in read_csv(folder / "cases.csv")}
    old_paired = {(r["regime"],r["policy"]):r for r in read_csv(folder / "paired.csv")}
    groups = defaultdict(dict)
    events = defaultdict(Counter)
    traffic = defaultdict(Counter)
    for record in jsonl(folder / "traces.jsonl"):
        name, regime, policy = (record[key] for key in ("case", "regime", "policy"))
        case = cases[name]
        budget = REGIMES[regime]
        assert record["budgets"] == asdict(budget)
        scored = independent_score(case, record["events"], budget)
        archived_row = archived.pop((name, regime, policy))
        for key, value in scored.items():
            if key != "wire_by_party":
                assert str(value) == archived_row[key], (name, regime, policy, key)
        target = groups[regime, policy]
        assert name not in target
        private_inputs = [(n.tick,n.user,n.revision) for n in case.notices]
        private_text_bytes = sum(len(n.text.encode("utf-8")) for n in case.notices)
        trace_inputs = []
        for e in record["events"]:
            ev = e["event"]
            events[regime,policy][ev] += 1
            if ev == "send":
                account = traffic[regime,policy,"protocol",e["sender"],e["receiver"],e["kind"]]
                account.update(events=1, bytes=e["bytes"])
            elif ev == "public_revision":
                account = traffic[regime,policy,"public",e["user"],"public channel","revision metadata"]
                account.update(events=1, bytes=e["bytes"])
            elif ev == "notice":
                trace_inputs.append((e["tick"],e["user"],e["revision"]))
        assert private_inputs == trace_inputs
        for n in case.notices:
            account = traffic[regime,policy,"private input","environment",n.user,"private notice text"]
            account.update(events=1, bytes=len(n.text.encode("utf-8")))
        target[name] = {**scored, "combined_bytes":scored["bytes"] + scored["public_bytes"],
                        "private_inputs":len(private_inputs), "private_bytes":private_text_bytes,
                        "all_input_inclusive_events":scored["all_messages"]+len(private_inputs),
                        "all_input_inclusive_bytes":scored["bytes"]+scored["public_bytes"]+private_text_bytes}
    assert not archived
    totals, stats, families = [], [], []
    for regime in REGIMES:
        a,b = (groups[regime,p] for p in POLICIES)
        assert a.keys() == b.keys() == cases.keys()
        for policy,table in zip(POLICIES,(a,b)):
            row = dict(regime=regime,policy=policy,cases=len(table))
            for key in (*METRICS,"public_notices","public_bytes","private_inputs","private_bytes"):
                row[key] = sum(r[key] for r in table.values())
            totals.append(row)
        for metric in METRICS:
            diffs = defaultdict(list)
            for name in cases:
                diffs[cases[name].family].append(a[name][metric]-b[name][metric])
            family_avg = {k:fmean(v) for k,v in sorted(diffs.items())}
            for key, avg in family_avg.items():
                families.append(dict(regime=regime,metric=metric,family=key,
                                     n_contracts=len(diffs[key]),delta_target_minus_rebid=avg))
            mean,lo,hi = bootstrap(diffs)
            paired = old_paired[regime,"targeted"]
            if "delta_"+metric in paired:
                assert (mean,lo,hi) == tuple(float(paired[prefix+metric]) for prefix in ("delta_","lower95_","upper95_"))
            t = sum(r[metric] for r in a.values())
            baseline = sum(r[metric] for r in b.values())
            stats.append(dict(regime=regime,metric=metric,total_target=t,total_rebid=baseline,
                              saving_pct=100*(baseline-t)/baseline if baseline else None,
                              mean_paired_delta=mean,bootstrap_low=lo,bootstrap_high=hi,
                              **exact_sign(list(family_avg.values())),
                              case_positive=sum(d>0 for v in diffs.values() for d in v),
                              case_ties=sum(d==0 for v in diffs.values() for d in v),
                              case_negative=sum(d<0 for v in diffs.values() for d in v),
                              leave_one_family_out_delta_min=min(fmean(v for k,v in family_avg.items() if k!=j) for j in family_avg),
                              leave_one_family_out_delta_max=max(fmean(v for k,v in family_avg.items() if k!=j) for j in family_avg)))
    csv_rows(OUT/"legacy_family.csv",families)
    csv_rows(OUT/"legacy_totals.csv",totals)
    csv_rows(OUT/"legacy_statistics.csv",stats)
    csv_rows(OUT/"legacy_events.csv",[dict(regime=r,policy=p,event=e,count=n)
             for (r,p),counts in sorted(events.items()) for e,n in sorted(counts.items())])
    csv_rows(OUT/"legacy_traffic.csv",[dict(regime=r,policy=p,channel=c,sender=s,receiver=z,kind=k,**counts)
             for (r,p,c,s,z,k),counts in sorted(traffic.items())])


def audit_model(cases):
    # Tokens in the old model-holdout CSV are per-input replay equivalents. There
    # were no calls on protocol queries, orders or receipts. Verify both the old
    # accounting and the equal-push comparison using the identical replay.
    records = RESOURCE / "data" / "qwen25_05b_cpu_replay.jsonl"
    parser = Parser("replay", replay=records)
    original = read_csv(RESOURCE / "results" / "model-holdout" / "cases.csv")
    keys = {request_key(n.text,len(c.starts)) for c in cases.values() for n in c.notices}
    per_case = {}
    for case in cases.values():
        parsed = [parser.parse(n.text,len(case.starts),case.cap) for n in case.notices]
        per_case[case.name] = [len(parsed),sum(p.input_tokens for p in parsed),sum(p.output_tokens for p in parsed)]
    token_keys = ("parses","input_tokens","output_tokens")
    for r in original:
        expected = per_case[r["case"]]
        assert expected == [sum(int(r[f"{u}_{k}"]) for u in ("A","B")) for k in token_keys]
    totals = []
    for regime,budget in REGIMES.items():
        for policy in POLICIES:
            row = Counter()
            for case in cases.values():
                run = VersionPushRun(case,policy,parser,budget)
                run.run()
                scored = independent_score(case,run.trace,budget)
                for key in ("gross_value","handoff_cost","net_value","messages","bytes","public_notices","rejected_transfers"):
                    row[key] += scored[key]
                for i,key in enumerate(token_keys):
                    total = sum(run.totals[u][key] for u in ("A","B"))
                    assert total == per_case[case.name][i]
                    row[key] += total
            totals.append(dict(regime=regime,policy=policy,cases=len(cases),**row))
    return dict(source_replay_records=len(parser.records),holdout_distinct_prompts=len(keys),
                holdout_unique_input_tokens=sum(parser.records[k]["input_tokens"] for k in keys),
                holdout_unique_output_tokens=sum(parser.records[k]["output_tokens"] for k in keys),
                replayed_holdout_equal_push=totals)


def main():
    pin_to_core()
    OUT.mkdir(parents=True,exist_ok=True)
    data = RESOURCE / "data" / "holdout.jsonl"
    require_freeze(RESOURCE/"data"/"freeze.json",data)
    cases = {c.name:c for c in read_cases(data)}
    audit_rules(cases)
    result = audit_model(cases)
    result["accounting"] = {
        "protocol":"All sent protocol envelopes. One send counted per packet.",
        "combined":"Protocol plus public author/version updates, counted once per notice after tick zero.",
        "input_inclusive":"Combined plus every private notice (including initialization). Private-input bytes are raw UTF-8 body sizes, with no envelope. This is an illustrative event/input accounting, not measured network traffic.",
        "model":"All policies parse identical private notices. Per-case tokens reflect saved response usage charged once per input; unique-token counts are for the held-out prompt subset. This audit uses replay with no live inference.",
        "inference":"Differences are targeted minus local_rebid. Exact two-sided signs omit tied family means. Percentages use pooled baseline totals. Absolute bootstrap averages families then resamples 12 family means with replacement (3,000 draws; seed 7506)."
    }
    (OUT/"legacy_model.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(f"Verified {len(cases)} contracts, {len(REGIMES)} regimes and both equal-push policies.")


if __name__ == "__main__":
    main()
