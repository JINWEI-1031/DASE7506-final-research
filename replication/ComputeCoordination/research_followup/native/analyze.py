"""Rescore prospectively recorded real process results at their original deadlines."""

import argparse
from collections import Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.stats import beta, binomtest

from capture import BLOCKS, OFFSETS_MS, design, digest

MS = 1_000_000


def bounds(k, n):
    lower = 0.0 if k == 0 else float(beta.ppf(0.0125, k, n - k + 1))
    upper = 1.0 if k == n else float(beta.ppf(0.9875, k + 1, n - k))
    return lower, upper


def compare(first, second):
    diffs = np.asarray(first, dtype=int) - np.asarray(second, dtype=int)
    positive = int(sum(diffs == 1))
    negative = int(sum(diffs == -1))
    pos_bounds, neg_bounds = bounds(positive, len(diffs)), bounds(negative, len(diffs))
    return {"first": int(sum(first)), "second": int(sum(second)), "n": len(diffs),
            "first_only": positive, "second_only": negative, "difference": float(np.mean(diffs)),
            "ci95": [pos_bounds[0] - neg_bounds[1], pos_bounds[1] - neg_bounds[0]],
            "exact_p": float(binomtest(positive, positive + negative).pvalue) if positive + negative else 1.0}


def decode(row, jobs, cpu):
    f = row["frame"]
    events = {m["type"]: m for m in f["offers_and_notices"]}
    origin = f["origin_ns"]
    assert f["deadline_ns"] == origin + 75 * MS and f["owner_deadline_ns"] == origin + 83 * MS
    assert not f["state_changes"]
    names = ["notice", "offer_fallback", "owner"]
    if f["arm"] != "late":
        names = ["offer_early"] + names
    assert list(events) == names and len(f["offers_and_notices"]) == len(names)
    for event, item in events.items():
        nominal = {"offer_early": "early", "offer_fallback": "fallback"}.get(event, event)
        assert item["due_ns"] == origin + OFFSETS_MS[nominal] * MS
        assert item["due_ns"] <= item["sent_ns"] <= item["recv_ns"]
        if event.startswith("offer"):
            assert item["published_for_ns"] == item["due_ns"]
            assert item["version"] == 1
    assert events["offer_fallback"]["actionable"] == 1
    if "offer_early" in events:
        assert events["offer_early"]["actionable"] == int(f["arm"] == "early")
    results = {r["job"]: r for r in f["results"]}
    assert set(results) == {"target", "owner"} and len(f["results"]) == 2
    for key, job in jobs.items():
        r = results[key]
        assert r["trial"] == f["trial"] and r["copy"] == 0 and r["rounds"] == job["rounds"]
        proof = hashlib.pbkdf2_hmac("sha256", bytes.fromhex(job["key"]), bytes.fromhex(job["salt"]), job["rounds"])
        assert r["digest"] == job["digest"] == proof.hex()
        assert r["dispatch"]["sent_ns"] <= r["dispatch"]["recv_ns"] <= r["work_start_ns"] <= r["work_end_ns"]
        assert r["work_end_ns"] <= r["sent_ns"] <= r["recv_ns"] <= r["check_ns"] <= r["ledger_done_ns"]
    assert results["target"]["eligible_version"] == results["target"]["version"] == 1
    assert results["target"]["authorized"] and results["target"]["token"] == events["notice"]["token"]
    target = int(results["target"]["ledger_done_ns"] < f["deadline_ns"])
    owner = int(results["owner"]["check_ns"] < f["owner_deadline_ns"])
    assert results["target"]["status"] == ("committed" if target else "expired")
    assert results["owner"]["status"] == ("owner_on_time" if owner else "owner_late")
    assert {p["role"] for p in row["placements"]} == {"ledger", "worker", "competitor"}
    assert all(p["affinity"] == [cpu] for p in row["placements"])
    batches = row["contender"]["batches"]
    assert (batches > 0) == (row["load"] == "competing")
    qualifying = events["offer_early"] if f["arm"] == "early" else events["offer_fallback"]
    assert max(qualifying["recv_ns"], events["notice"]["recv_ns"]) <= f["qualification_ns"] <= results["target"]["dispatch"]["sent_ns"]
    return {"block": f["block"], "position": f["position"], "load": row["load"], "arm": f["arm"],
            "target": target, "owner": owner, "both": target * owner, "timely_jobs": target + owner,
            "fallback_late_ms": (events["offer_fallback"]["sent_ns"] - events["offer_fallback"]["due_ns"]) / MS,
            "target_checked_ms": (results["target"]["ledger_done_ns"] - origin) / MS,
            "owner_checked_ms": (results["owner"]["check_ns"] - origin) / MS,
            "offer_bytes": sum(x["frame_bytes"] for x in events.values() if x["type"].startswith("offer")),
            "cpu_batches": batches, "competitor_cpu_ms": row["contender"]["cpu_ns"] / MS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    opts = parser.parse_args()
    opts.output.mkdir(parents=True, exist_ok=True)
    meta = json.loads((opts.data / "freeze.json").read_text(encoding="utf-8"))
    completion = json.loads((opts.data / "completion.json").read_text(encoding="utf-8"))
    assert digest(opts.data / "frames.jsonl.gz") == completion["raw_sha256"]
    records = []
    indexed = {}
    with gzip.open(opts.data / "frames.jsonl.gz", "rt", encoding="utf-8") as stream:
        for block, jobs, order in design():
            for position, (load, arm) in enumerate(order):
                decoded = decode(json.loads(next(stream)), jobs, meta["cpu"])
                assert [decoded[k] for k in ["block", "position", "load", "arm"]] == [block, position, load, arm]
                indexed[block, load, arm] = decoded
                records.append(decoded)
        assert not stream.read().strip()
    for block in range(BLOCKS):
        for load in ["quiet", "competing"]:
            assert indexed[block, load, "early"]["offer_bytes"] == indexed[block, load, "sham"]["offer_bytes"]
    with (opts.output / "trials.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    outcomes, arm_rows = {}, {}
    deltas = {}
    for load in ("competing", "quiet"):
        outcomes[load] = {}
        arm_rows[load] = {}
        for arm in ("early", "sham", "late"):
            group = [indexed[b, load, arm] for b in range(BLOCKS)]
            arm_rows[load][arm] = {outcome: sum(r[outcome] for r in group) for outcome in ["target", "owner", "both", "timely_jobs"]}
            for metric in ["fallback_late_ms", "target_checked_ms", "owner_checked_ms", "cpu_batches", "competitor_cpu_ms"]:
                arm_rows[load][arm][metric + "_p50_p95"] = np.percentile([r[metric] for r in group], [50, 95]).tolist()
        for other in ("sham", "late"):
            outcomes[load][other] = {}
            for metric in ("target", "owner", "both"):
                early = [indexed[b, load, "early"][metric] for b in range(BLOCKS)]
                control = [indexed[b, load, other][metric] for b in range(BLOCKS)]
                outcomes[load][other][metric] = compare(early, control)
                if other == "sham" and metric == "target":
                    deltas[load] = np.array(early) - np.array(control)
            job_diffs = np.array([indexed[b, load, "early"]["timely_jobs"] - indexed[b, load, other]["timely_jobs"] for b in range(BLOCKS)])
            job_bootstrap = np.random.default_rng(75064105).choice(job_diffs, (10000, BLOCKS), replace=True).mean(axis=1)
            outcomes[load][other]["timely_jobs"] = {"difference": float(job_diffs.mean()),
                "bootstrap_ci95": np.percentile(job_bootstrap, [2.5, 97.5]).tolist()}
    interaction = deltas["competing"] - deltas["quiet"]
    sampler = np.random.default_rng(75064104)
    simulated = sampler.choice(interaction, (10000, BLOCKS), replace=True).mean(axis=1)
    primary = outcomes["competing"]["sham"]["target"]
    summary = {"blocks": BLOCKS, "trials": len(records), "validated_job_proofs": 2 * len(records),
               "raw_sha256": completion["raw_sha256"], "tested_cpu": meta["cpu"], "arms": arm_rows,
               "primary": primary, "supports_material_positive_effect": primary["difference"] >= 0.10 and primary["ci95"][0] > 0,
               "paired": outcomes, "interaction": {"difference": float(interaction.mean()),
               "bootstrap_ci95": np.percentile(simulated, [2.5, 97.5]).tolist()},
               "offer_byte_counts": dict(Counter(r["offer_bytes"] for r in records))}
    (opts.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"primary": primary, "arms": arm_rows, "interaction": summary["interaction"]}, indent=2))


if __name__ == "__main__":
    main()
