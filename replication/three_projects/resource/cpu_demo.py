"""Replay authorized assignment changes to real, serialized CPU jobs."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from run import REGIMES, jsonl
from scenarios import cases
from scoring import independent_score
from scoped import evidence


def pin_to_core():
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.GetProcessAffinityMask.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                                                  ctypes.POINTER(ctypes.c_size_t))
        kernel.SetProcessAffinityMask.argtypes = (ctypes.c_void_p, ctypes.c_size_t)
        process = kernel.GetCurrentProcess()
        allowed, system = ctypes.c_size_t(), ctypes.c_size_t()
        if not kernel.GetProcessAffinityMask(process, ctypes.byref(allowed), ctypes.byref(system)):
            raise ctypes.WinError(ctypes.get_last_error())
        first = allowed.value & -allowed.value
        if not first or not kernel.SetProcessAffinityMask(process, first):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.GetProcessAffinityMask(process, ctypes.byref(allowed), ctypes.byref(system)):
            raise ctypes.WinError(ctypes.get_last_error())
        core = first.bit_length() - 1
        if allowed.value != first or kernel.GetCurrentProcessorNumber() != core:
            raise RuntimeError("worker could not verify single-core Windows affinity")
        return core
    if hasattr(os, "sched_getaffinity") and hasattr(os, "sched_setaffinity"):
        core = min(os.sched_getaffinity(0))
        os.sched_setaffinity(0, {core})
        if os.sched_getaffinity(0) != {core}:
            raise RuntimeError("worker could not verify single-core Linux affinity")
        return core
    raise RuntimeError("this pilot requires Windows or Linux process affinity support")


def work(tag):
    return hashlib.pbkdf2_hmac("sha256", tag.encode("utf-8"), b"DASE7506", 100_000).hex()


def worker(tag):
    core = pin_to_core()
    start = time.perf_counter_ns()
    cpu = time.process_time_ns()
    sha = work(tag)
    return {"tag": tag, "pid": os.getpid(), "cpu_core": core, "cpu_ns": time.process_time_ns() - cpu,
            "start_ns": start, "end_ns": time.perf_counter_ns(), "sha256": sha, "status": "completed"}


def selected_workloads(path):
    desired = {"dev:owner_release:00", "dev:owner_retains:00"}
    rows = [row for row in jsonl(path) if row["case"] in desired and row["policy"] == "targeted"
            and row["regime"] == "low"]
    if {row["case"] for row in rows} != desired:
        raise ValueError("main trace must include targeted low-budget owner_release and owner_retains")
    fixtures = {case.name: case for case in cases("dev") if case.name in desired}
    for row in rows:
        independent_score(fixtures[row["case"]], row["events"], REGIMES["low"])
        yield row["case"], [event for event in row["events"] if event["event"] in {"start", "commit"}]
    for row in evidence()["rows"]:
        if row["case"] not in {"retained_outside_scope", "confirmation_missing"} or row["policy"] != "scoped":
            continue
        events = [{"tick": tick, "event": "start", "slot": slot, "owner": row["resulting_owners"][slot]}
                  for slot, tick in enumerate(row["starts"])]
        if row["accepted"]:
            events.append({"tick": row["finalize"], "event": "commit", "accepted": True,
                           "slots": [row["attempted_slot"] - 1]})
        yield "scoped:" + row["case"], sorted(events, key=lambda event: event["tick"])


def dispatch(name, events, tick_seconds):
    started = set()
    origin = time.perf_counter_ns()
    active_owners = list("AAAA")
    jobs = []
    commits = []
    for event in events:
        scheduled_ns = origin + int(event["tick"] * tick_seconds * 1e9)
        remaining = (scheduled_ns - time.perf_counter_ns()) / 1e9
        if remaining > 0:
            time.sleep(remaining)
        if event["event"] == "commit" and event["accepted"]:
            if started.intersection(event["slots"]):
                raise AssertionError("physical dispatch refused migration of a started job")
            for slot in event["slots"]:
                active_owners[slot] = "B" if active_owners[slot] == "A" else "A"
            commits.append({"tick": event["tick"], "slots": event["slots"], "owners": "".join(active_owners)})
        if event["event"] != "start":
            continue
        slot = event["slot"]
        owner = event["owner"]
        if owner != active_owners[slot] or slot in started:
            raise AssertionError("dispatch disagrees with authorized ownership or tried a duplicate start")
        started.add(slot)
        tag = f"{name}/s{slot + 1}/{owner}"
        measured = subprocess.run([sys.executable, "-B", __file__, "--worker", tag],
                                  check=True, text=True, capture_output=True, timeout=15)
        row = json.loads(measured.stdout)
        if not (row["status"] == "completed" and row["sha256"] == work(tag) and row["cpu_ns"] > 0
                and row["start_ns"] >= scheduled_ns
                and (not jobs or row["start_ns"] >= jobs[-1]["end_ns"])):
            raise AssertionError(f"worker receipt failed verification for {tag}: {row}; scheduled={scheduled_ns}")
        jobs.append({"slot": slot + 1, "tick": event["tick"], "owner": owner,
                     "scheduled_ns": scheduled_ns, **row})
    if started != set(range(4)) or len({job["cpu_core"] for job in jobs}) != 1:
        raise AssertionError("four jobs did not share a single pinned core")
    return {"scenario": name, "commits": commits, "jobs": jobs, "final_owners": "".join(active_owners)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--traces", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--tick-seconds", type=float, default=0.09)
    cli.add_argument("--worker", help=argparse.SUPPRESS)
    args = cli.parse_args()
    if args.worker:
        print(json.dumps(worker(args.worker)))
        return
    if not args.traces or not args.out or args.tick_seconds <= 0:
        cli.error("provide --traces, --out and a positive tick duration")
    workloads = [dispatch(name, events, args.tick_seconds) for name, events in selected_workloads(args.traces)]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"platform": sys.platform, "tick_seconds": args.tick_seconds,
                                     "workloads": workloads}, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {sum(len(workload['jobs']) for workload in workloads)} single-core jobs in {args.out}")


if __name__ == "__main__":
    main()
