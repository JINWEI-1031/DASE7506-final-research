"""Evaluate paired policies on the manifest-locked input with the original independent scorer."""
from __future__ import annotations

import argparse
import csv
import ctypes
import gzip
import json
import os
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from freeze_suite import DATA, HERE, LABELS, sha, source_hashes
from cache_audit import VersionPushRun
from language import Parser
from run import REGIMES, read_cases
from scoring import independent_score

POLICIES = ("targeted", "local_rebid")
FIELDS = ("gross_value", "handoff_cost", "net_value", "messages", "bytes", "public_notices",
          "public_bytes", "all_messages", "value_A", "value_B", "baseline_A", "baseline_B",
          "holder_loss_A", "holder_loss_B", "moves", "idle_slots", "locked_moves",
          "locked_attempts", "rejected_transfers", "assignment")


def one_cpu():
    if sys.platform == "win32":
        handle = ctypes.c_void_p(-1)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        allowed, system = ctypes.c_size_t(), ctypes.c_size_t()
        if not kernel.GetProcessAffinityMask(handle, ctypes.byref(allowed), ctypes.byref(system)):
            raise ctypes.WinError(ctypes.get_last_error())
        selected = allowed.value & -allowed.value
        if not kernel.SetProcessAffinityMask(handle, ctypes.c_size_t(selected)):
            raise ctypes.WinError(ctypes.get_last_error())
        return selected.bit_length() - 1
    if hasattr(os, "sched_setaffinity"):
        cpu = min(os.sched_getaffinity(0))
        os.sched_setaffinity(0, {cpu})
        return cpu
    raise RuntimeError("A one-logical-CPU affinity API is required")


def checked_cases(folder):
    manifest = json.loads((folder / "freeze.json").read_text(encoding="utf-8"))
    if manifest["sources"] != source_hashes():
        raise ValueError("Protocol, scorer, generator or plan changed")
    if manifest["budgets"] != {label: asdict(REGIMES[label]) for label in LABELS}:
        raise ValueError("Regime changed")
    with gzip.open(folder / "contracts.jsonl.gz", "rb") as src:
        raw = src.read()
    if sha(raw) != manifest["uncompressed_sha256"]:
        raise ValueError("Contracts changed")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "contracts.jsonl"
        path.write_bytes(raw)
        cases = list(read_cases(path))
    if len(cases) != manifest["contracts"] or len({c.name for c in cases}) != len(cases):
        raise ValueError("Contract count or identifiers changed")
    return cases


def score(case, policy, budget, parser):
    run = VersionPushRun(case, policy, parser, budget)
    outcome = run.run()
    m = independent_score(case, run.trace, budget)
    if (m["assignment"] != "".join(outcome.assignments) or m["net_value"] !=
            sum(outcome.utility.values()) - outcome.move_cost or m["moves"] != outcome.moves
            or m["idle_slots"] != outcome.idle or m["messages"] != run.messages
            or m["bytes"] != run.bytes):
        raise AssertionError(case.name)
    row = {k: m[k] for k in FIELDS}
    row.update(budget_blocks=run.denied_packets, gate_skips=run.gate_skips,
               direct_cache_pushes=sum(e["event"] == "send" and e["kind"] == "cache_push"
                                       for e in run.trace),
               owner_notices=len(case.notices), parser_calls=sum(t["parses"] for t in run.totals.values()),
               parse_errors=sum(t["parse_errors"] for t in run.totals.values()),
               combined_bytes=m["bytes"] + m["public_bytes"], cache_hits=run.cache_hits,
               stale_rounds=run.stale_rounds)
    if row["parser_calls"] != len(case.notices) or row["parse_errors"]:
        raise AssertionError("Unexpected parser result on frozen template")
    return row, run.trace


def evaluate(data, output):
    cpu = one_cpu()
    cases = checked_cases(data)
    output.mkdir(parents=True, exist_ok=True)
    parser = Parser()
    extremes = {}
    with (output / "runs.csv").open("w", encoding="utf-8", newline="") as csvfile:
        writer = None
        for case in cases:
            for label in LABELS:
                budget = REGIMES[label]
                rows, traces = {}, {}
                for policy in POLICIES:
                    row, traces[policy] = score(case, policy, budget, parser)
                    rows[policy] = row
                    long_row = dict(case=case.name, seed=int(case.name.split("/")[0]), family=case.family,
                                    regime=label, policy=policy, **row)
                    if writer is None:
                        writer = csv.DictWriter(csvfile, fieldnames=list(long_row))
                        writer.writeheader()
                    writer.writerow(long_row)
                target, ref = (rows[key] for key in POLICIES)
                effects = {"net_delta": target["net_value"] - ref["net_value"],
                           "packet_saving": ref["messages"] - target["messages"]}
                for endpoint, effect in effects.items():
                    for direction in ("min", "max"):
                        key = "/".join((label, endpoint, direction))
                        best = extremes.get(key)
                        if best and not (effect < best["effect"] if direction == "min" else effect > best["effect"]):
                            continue
                        extremes[key] = dict(effect=effect, case=asdict(case), metrics=rows, traces=traces)
    (output / "extreme_traces.json").write_text(json.dumps(extremes, indent=2)+"\n", encoding="utf-8")
    print(f"{len(cases)} contracts; {len(cases) * len(LABELS) * 2} scores verified on logical CPU {cpu}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data", type=Path, default=DATA)
    cli.add_argument("--out", type=Path, default=HERE / "results")
    args = cli.parse_args()
    evaluate(args.data, args.out)
