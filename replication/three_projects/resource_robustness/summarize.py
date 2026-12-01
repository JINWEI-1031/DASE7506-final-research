"""Paired accounting and paired seed bootstrap for the frozen six-family suite."""
from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from evaluate import POLICIES, one_cpu
from freeze_suite import FAMILIES, HERE, LABELS, N, SEEDS, REGIMES

METRICS = ("gross_value", "handoff_cost", "net_value", "messages", "all_messages",
           "bytes", "combined_bytes", "owner_notices", "parser_calls", "parse_errors",
           "private_inclusive_events", "value_A", "value_B", "worst_user_value",
           "holder_loss_A", "holder_loss_B", "idle_slots", "moves", "locked_moves",
           "locked_attempts", "rejected_transfers", "public_notices", "public_bytes",
           "priced_net")
CI_DELTAS = ("net_value","messages","all_messages","bytes","combined_bytes","priced_net",
             "value_A","value_B","worst_user_value","idle_slots","rejected_transfers")
CI_RATIO = ("messages","all_messages","bytes","combined_bytes","private_inclusive_events")
NBOOT, BOOT_SEED = 5000, 361103


def csv_write(path, rows):
    with path.open("w",encoding="utf-8",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def numrow(row):
    typed = {k:int(v) for k,v in row.items() if k not in
             ("case","seed","family","regime","policy","assignment")}
    typed["worst_user_value"] = min(typed["value_A"],typed["value_B"])
    typed["private_inclusive_events"] = typed["all_messages"]+typed["owner_notices"]
    # Keep cents exactly representable as integers until reporting.
    price = round(100 * REGIMES[row["regime"]].message_cost)
    typed["priced_net"] = 100*typed["net_value"]-price*typed["messages"]
    return typed


def read_pairs(path):
    items = defaultdict(dict)
    with path.open(encoding="utf-8",newline="") as source:
        for row in csv.DictReader(source):
            name, seed, family, label = row["case"],int(row["seed"]),row["family"],row["regime"]
            assert seed in SEEDS and family in FAMILIES and label in LABELS
            policies = items[label,seed,family,name]
            assert row["policy"] in POLICIES and row["policy"] not in policies
            policies[row["policy"]] = numrow(row)
    assert len(items)==len(SEEDS)*len(FAMILIES)*N*len(LABELS)
    counts = Counter((r,s,f) for r,s,f,_ in items)
    assert all(v==N for v in counts.values())
    for key,policies in sorted(items.items()):
        a,b = (policies[p] for p in POLICIES)
        for common in ("public_notices","public_bytes","owner_notices","parser_calls","parse_errors"):
            assert a[common]==b[common]
        yield *key,a,b


def groups(family):
    return (family,"overall","random_only") if family in ("sparse_random","dense_random") else (family,"overall")


def aggregate_sample(pairs):
    totals = Counter(n=len(pairs))
    for name,a,b in pairs:
        for key in METRICS:
            totals["t_"+key] += a[key]
            totals["r_"+key] += b[key]
        net,packets = a["net_value"]-b["net_value"], b["messages"]-a["messages"]
        effects = {"net": net, "packet_saving":packets,
                   "priced_net":a["priced_net"]-b["priced_net"],
                   "A":a["value_A"]-b["value_A"], "B":a["value_B"]-b["value_B"],
                   "worst_user":a["worst_user_value"]-b["worst_user_value"]}
        for key,delta in effects.items():
            direction = "positive" if delta>0 else "negative" if delta<0 else "zero"
            totals[key+"_"+direction] += 1
        if net==packets==0:
            totals["pareto_tie"] += 1
        elif net>=0 and packets>=0:
            totals["pareto_better"] += 1
        elif net<=0 and packets<=0:
            totals["pareto_worse"] += 1
        else:
            totals["pareto_tradeoff"] += 1
    return totals


def simple_summary(label,group,seed,pairs,sums):
    n=sums["n"]
    row={"regime":label,"group":group,"seed":seed,"n":n}
    for k in METRICS:
        scale = 100 if k=="priced_net" else 1
        t,r = sums["t_"+k],sums["r_"+k]
        row[k+"_target_sum"],row[k+"_rebid_sum"] = t/scale,r/scale
        row[k+"_delta_mean"]=(t-r)/(n*scale)
        if k in CI_RATIO:
            row[k+"_saving_pct"]=100*(r-t)/r if r else None
    for k in ("net","packet_saving","priced_net","A","B","worst_user"):
        for d in ("positive","zero","negative"):
            row[k+"_"+d]=sums[k+"_"+d]
    for d in ("better","tie","worse","tradeoff"):
        row["pareto_"+d]=sums["pareto_"+d]
    for k,sign in (("net_value",1),("messages",-1),("priced_net",1),("value_A",1),("value_B",1),
                   ("worst_user_value",1)):
        # sorted case IDs break ties; extrema are descriptive, post-outcome choices.
        diffs=[(sign*(a[k]-b[k]),name) for name,a,b in pairs]
        for direction,fn in (("min",min),("max",max)):
            effect=fn(d for d,_ in diffs)
            row[f"{k}_{direction}_individual_effect"] = effect/(100 if k=="priced_net" else 1)
            row[f"{k}_{direction}_first_case"] = min(name for d,name in diffs if d==effect)
    return row


def percentile(sorted_values,p):
    index=p*(len(sorted_values)-1)
    i=int(index)
    return sorted_values[i]+(index-i)*(sorted_values[min(i+1,len(sorted_values)-1)]-sorted_values[i])


def intervals(label,group,batches,draws):
    # The seed indexes for a resample are shared by both policies, all endpoints,
    # and all families. All original seed clusters have the same number of cases.
    ordered=[batches[seed] for seed in SEEDS]
    n=sum(b["n"] for b in ordered)
    assert len({b["n"] for b in ordered})==1
    output=[]
    for k in dict.fromkeys((*CI_DELTAS,*CI_RATIO)):
        r=[b["r_"+k] for b in ordered]
        d=[b["t_"+k]-b["r_"+k] for b in ordered]
        full_d=sum(d)
        d_draws=[sum(d[i] for i in idx) for idx in draws]
        if k in CI_DELTAS:
            scale=n*(100 if k=="priced_net" else 1)
            x=sorted(v/scale for v in d_draws)
            output.append(dict(regime=label,group=group,metric=k,statistic="mean_target_minus_rebid",
                               estimate=full_d/scale,low95=percentile(x,.025),high95=percentile(x,.975),
                               usable_draws=len(x)))
        if k in CI_RATIO:
            # Ratios use the resampled reference total, never an average of percentages.
            x=[]
            for idx,s in zip(draws,d_draws):
                ref=sum(r[i] for i in idx)
                if ref:
                    x.append(-100*s/ref)
            x.sort()
            output.append(dict(regime=label,group=group,metric=k,statistic="pooled_saving_pct",
                               estimate=-100*full_d/sum(r) if sum(r) else None,
                               low95=percentile(x,.025) if x else None,
                               high95=percentile(x,.975) if x else None,usable_draws=len(x)))
    return output


def summarize(folder):
    one_cpu()
    datasets=defaultdict(list)
    for label,seed,family,name,a,b in read_pairs(folder/"runs.csv"):
        for group in groups(family):
            datasets[label,group,seed].append((name,a,b))
    rng=random.Random(BOOT_SEED)
    draws=[rng.choices(range(len(SEEDS)),k=len(SEEDS)) for _ in range(NBOOT)]
    rows,seed_rows,ci=[],[],[]
    for label in LABELS:
        for group in ("overall","random_only",*FAMILIES):
            batches={}
            full=[]
            for seed in SEEDS:
                pairs=datasets[label,group,seed]
                batches[seed]=aggregate_sample(pairs)
                full.extend(pairs)
                seed_rows.append(simple_summary(label,group,seed,pairs,batches[seed]))
            merged=Counter()
            for batch in batches.values():
                merged.update(batch)
            rows.append(simple_summary(label,group,"all",full,merged))
            ci.extend(intervals(label,group,batches,draws))
    csv_write(folder/"group_summary.csv",rows)
    csv_write(folder/"seed_group_summary.csv",seed_rows)
    csv_write(folder/"paired_seed_intervals.csv",ci)
    notes = {
        "group_sizes":"Within each regime: 12 independent seeds x 48 contracts per seed per named family. overall combines 6 equally weighted families; random_only combines sparse_random and dense_random.",
        "pair":"targeted and local_rebid on the same contract, rule frontend, equal proactive cache; regimes are repeated on the same contracts.",
        "signs":"Every delta is targeted minus local_rebid. Packet saving and all relative savings are local_rebid minus targeted (positive is fewer packets). For messages_min/max_individual_effect, positive means fewer packets. Pareto compares net task value and packet count.",
        "net":"gross task value minus handoff costs. priced_net also subtracts each policy's protocol packets times the original scenario price (0.05 or 0.35). A common public revision term would cancel in its paired difference.",
        "worst_user":"min(value_A,value_B) computed separately per policy, then paired; identities of the worse-off users can differ.",
        "private_inclusive_events":"protocol packets + public metadata notifications + private owner input occurrences; a wider event count with no assertion that every input used a network packet.",
        "intervals":"Pointwise 95% percentile intervals for the fixed workload generator. Seed-level paired bootstrap with replacement (12 seeds, 5000 draws, PRNG 361103); linear interpolation at 2.5% and 97.5%. Ratio denominator recomputed in each draw. Endpoints and groups share the same resampled indexes. These do not quantify selection of stress families or uncertainty in using this generator for a real workload.",
        "extrema":"Per contract observed extreme, lexicographically smallest case identifier for tied extrema. Illustrative post hoc selections."
    }
    (folder/"summary_definitions.json").write_text(json.dumps(notes,indent=2)+"\n",encoding="utf-8")
    print(f"{len(rows)} groups; {len(seed_rows)} group-seed summaries; {len(ci)} intervals.")


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--results",type=Path,default=HERE/"results")
    summarize(cli.parse_args().results)
