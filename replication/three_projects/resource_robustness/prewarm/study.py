"""Freeze new inputs, then evaluate a metered, delayed initial-price publication."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import random
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from evaluate import one_cpu
from freeze_suite import FAMILIES,LABELS,REGIMES,SOURCE_FILES,paired_contract
from cache_audit import VersionPushRun
from language import Parser
from run import read_cases
from scoring import independent_score
from simulation import OTHER,wire_bid

SEEDS=tuple(range(9174201,9174209))
PER_CELL=12
ARMS=("cold_targeted","cold_local_rebid","warm_targeted","warm_local_rebid")
CONTRASTS=(("warm_targeted","cold_targeted"),("warm_targeted","cold_local_rebid"),
           ("warm_targeted","warm_local_rebid"),("cold_targeted","cold_local_rebid"),
           ("warm_local_rebid","cold_local_rebid"))
CLUSTER_DRAWS=2000
STAT_SEED=713405
KEYS=("net_value","gross_value","handoff_cost","messages","all_messages","bytes","combined_bytes",
      "priced_net","value_A","value_B","rejected_transfers","locked_moves","locked_attempts",
      "moves","idle_slots","budget_blocks","initial_packets","initial_bytes","initial_stale","initial_stale_tick1")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def locks():
    sources=(*SOURCE_FILES,HERE.parent/"evaluate.py",Path(__file__),HERE/"PLAN.md")
    return {p.relative_to(HERE.parent.parent).as_posix():sha(p.read_bytes().replace(b"\r\n",b"\n")) for p in sources}


def freeze(data):
    data.mkdir(parents=True,exist_ok=True)
    output=data/"contracts.jsonl.gz"
    manifest=data/"freeze.json"
    if manifest.exists() or output.exists():
        raise FileExistsError("Regenerate into a new directory")
    digest=hashlib.sha256()
    with output.open("xb") as dest,gzip.GzipFile(filename="",fileobj=dest,mode="wb",mtime=0) as z:
        for s in SEEDS:
            for f in FAMILIES:
                for j in range(PER_CELL):
                    line=(json.dumps(asdict(paired_contract(s,f,j)),separators=(",",":"))+"\n").encode()
                    z.write(line)
                    digest.update(line)
    m=dict(seeds=SEEDS,per_cell=PER_CELL,families=FAMILIES,contracts=len(SEEDS)*len(FAMILIES)*PER_CELL,
           sources=locks(),contracts_sha256=digest.hexdigest(),budgets={k:asdict(REGIMES[k]) for k in LABELS})
    manifest.write_text(json.dumps(m,indent=2)+"\n",encoding="utf-8",newline="\n")
    print("Frozen:",m["contracts"],digest.hexdigest(),flush=True)


def read_input(data):
    m=json.loads((data/"freeze.json").read_text(encoding="utf-8"))
    raw=gzip.decompress((data/"contracts.jsonl.gz").read_bytes())
    assert (m["sources"]==locks() and m["contracts_sha256"]==sha(raw)
            and m["budgets"]=={k:asdict(REGIMES[k]) for k in LABELS})
    with tempfile.TemporaryDirectory() as t:
        p=Path(t)/"contracts.jsonl"
        p.write_bytes(raw)
        cases=list(read_cases(p))
    assert len(cases)==len({c.name for c in cases})==m["contracts"]
    return cases


class PrewarmRun(VersionPushRun):
    def trigger(self,updates):
        super().trigger(updates)
        if self.now==0:
            for owner in ("A","B"):
                bid=self.local[owner]
                def delivered(initial=bid):
                    fresh=self.is_fresh(initial)
                    self.log("initial_quote_arrival",user=initial.user,revision=initial.revision,fresh=fresh)
                    if fresh:
                        self.sync(initial)
                self.send(owner,OTHER[owner],"initial_quote",wire_bid(bid),delivered)


def execute(case,arm,budget,parser):
    warming,policy=arm.split("_",1)
    engine=PrewarmRun if warming=="warm" else VersionPushRun
    run=engine(case,policy,parser,budget)
    outcome=run.run()
    m=independent_score(case,run.trace,budget)
    assert (m["assignment"]=="".join(outcome.assignments) and m["messages"]==run.messages
            and m["bytes"]==run.bytes and m["net_value"]==sum(outcome.utility.values())-outcome.move_cost)
    initial=[e for e in run.trace if e["event"]=="send" and e["kind"]=="initial_quote"]
    arrivals=[e for e in run.trace if e["event"]=="initial_quote_arrival"]
    if warming=="cold":
        control=VersionPushRun(case,policy,parser,budget)
        control.run()
        assert run.trace==control.trace and not initial and not arrivals
    else:
        assert len(initial)==len(arrivals)==2
        assert sorted((e["sender"],e["receiver"]) for e in initial)==[("A","B"),("B","A")]
        for e in initial:
            owner=e["sender"]
            first=next(n for n in case.notices if n.tick==0 and n.user==owner)
            p=parser.parse(first.text,len(case.starts),case.cap)
            assert p.quote == first.truth
            assert e["tick"]==0 and e["payload"]=={"user":owner,"revision":first.revision,"quote":asdict(p.quote)}
        for e in arrivals:
            assert e["tick"]==case.latency
            latest=[n for n in case.notices if n.user==e["user"] and n.tick<=case.latency][-1]
            assert e["fresh"] == (latest.revision==e["revision"])
        for i,e in enumerate(run.trace):
            if e["event"]=="initial_quote_arrival":
                next_is_own_sync=(run.trace[i+1]["event"]=="cache_sync" and run.trace[i+1]["user"]==e["user"]
                                  and run.trace[i+1]["revision"]==e["revision"])
                assert e["fresh"]==next_is_own_sync
    m.update(combined_bytes=m["bytes"]+m["public_bytes"],budget_blocks=run.denied_packets,
             initial_packets=len(initial),initial_bytes=sum(e["bytes"] for e in initial),
             initial_stale=sum(not e["fresh"] for e in arrivals),
             initial_stale_tick1=sum(e["tick"]==1 and not e["fresh"] for e in arrivals),
             priced_net=m["net_value"]-m["messages"]*budget.message_cost)
    return {k:m[k] for k in KEYS}


def write_csv(path,rows):
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def evaluate(data,out):
    cases=read_input(data)
    out.mkdir(parents=True,exist_ok=True)
    parser=Parser()
    pairs=defaultdict(list)
    stale_examples=[]
    with (out/"runs.csv").open("w",encoding="utf-8",newline="") as fh:
        writer=None
        for case in cases:
            seed=int(case.name.split("/")[0])
            for label in LABELS:
                scored={}
                for arm in ARMS:
                    result=execute(case,arm,REGIMES[label],parser)
                    scored[arm]=result
                    row=dict(case=case.name,seed=seed,family=case.family,regime=label,arm=arm,**result)
                    if writer is None:
                        writer=csv.DictWriter(fh,fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    if result["initial_stale_tick1"] and len(stale_examples)<8:
                        stale_examples.append(dict(case=case.name,arm=arm,regime=label,count=result["initial_stale_tick1"]))
                gs=[case.family,"overall"]
                if case.family in ("sparse_random","dense_random"):
                    gs.append("random_only")
                for g in gs:
                    pairs[label,g,seed].append((case.name,scored))
    assert stale_examples, "No actual tick-1 stale initial quote was observed"
    (out/"tick1_stale_examples.json").write_text(json.dumps(stale_examples,indent=2)+"\n",encoding="utf-8")
    summaries(out,pairs)


def stats(pairs,a,b):
    row=Counter(n=len(pairs))
    for _,arms in pairs:
        x,y=arms[a],arms[b]
        for k in KEYS:
            row["a_"+k]+=x[k]
            row["b_"+k]+=y[k]
        for k in ("net_value","messages","priced_net"):
            dx=round(x[k]-y[k],6)
            row[k+("_positive" if dx>0 else "_negative" if dx<0 else "_zero")]+=1
    return row


def expanded(label,g,s,a,b,row,pairs):
    n=row["n"]
    o=dict(regime=label,group=g,seed=s,arm_a=a,arm_b=b,n=n)
    for k in KEYS:
        o[k+"_a_sum"]=round(row["a_"+k],5)
        o[k+"_b_sum"]=round(row["b_"+k],5)
        o[k+"_delta_mean"]=round((row["a_"+k]-row["b_"+k])/n,8)
    for k in ("net_value","messages","priced_net"):
        for sign in ("positive","zero","negative"):
            o[k+"_"+sign]=row[k+"_"+sign]
    for k in ("net_value","messages"):
        d=[(arms[a][k]-arms[b][k],name) for name,arms in pairs]
        o[k+"_min"],o[k+"_min_example"]=min(d)
        o[k+"_max"]=max(e for e,_ in d)
    return o


def summaries(out,pairs):
    rng=random.Random(STAT_SEED)
    draws=[rng.choices(range(len(SEEDS)),k=len(SEEDS)) for _ in range(CLUSTER_DRAWS)]
    summary,by_seed,intervals=[],[],[]
    for label in LABELS:
        for g in ("overall","random_only",*FAMILIES):
            for a,b in CONTRASTS:
                full=[]
                batches=[]
                sums=Counter()
                for seed in SEEDS:
                    sample=pairs[label,g,seed]
                    full.extend(sample)
                    batch=stats(sample,a,b)
                    batches.append(batch)
                    sums.update(batch)
                    by_seed.append(expanded(label,g,seed,a,b,batch,sample))
                summary.append(expanded(label,g,"all",a,b,sums,full))
                for k in ("net_value","messages","priced_net"):
                    vals=[(e["a_"+k]-e["b_"+k])/e["n"] for e in batches]
                    simulated=sorted(sum(vals[i] for i in ids)/len(SEEDS) for ids in draws)
                    # Nearest-rank empirical quantiles for 2,000 draws.
                    intervals.append(dict(regime=label,group=g,arm_a=a,arm_b=b,metric=k,
                                          estimate=sum(vals)/len(vals),low95=simulated[49],high95=simulated[1949]))
    write_csv(out/"group_contrasts.csv",summary)
    write_csv(out/"seed_group_contrasts.csv",by_seed)
    write_csv(out/"seed_intervals.csv",intervals)
    print("Verified all paired arms and saved",len(summary),"contrasts.",flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=("freeze","evaluate"))
    cli.add_argument("--data",type=Path,default=HERE/"data")
    cli.add_argument("--out",type=Path,default=HERE/"results")
    args=cli.parse_args()
    one_cpu()
    if args.mode=="freeze":
        freeze(args.data)
    else:
        evaluate(args.data,args.out)
