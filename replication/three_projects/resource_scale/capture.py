"""Run the frozen extraction requests on the local, pinned CPU runtime."""

import argparse
import ctypes
import json
import os
import platform
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from statistics import fmean, median

from inputs import HERE, jsonl, load_frozen
import runtime


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (key, ctypes.c_size_t) for key in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )
    ]


def windows_peak_rss(pid):
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000 | 0x0010, False, pid)
    if not handle:
        return None
    try:
        counters = MemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        get_memory = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
        get_memory.argtypes = (wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD)
        if get_memory(handle, ctypes.byref(counters), counters.cb):
            return counters.PeakWorkingSetSize
        return None
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def traced_server(lock_path, log, port, threads, model_path=None, server_path=None):
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    model = (model_path or lock_path.parent / lock["model"]["filename"]).resolve()
    binary = (server_path or lock_path.parent / lock["server"]["executable"]).resolve()
    # Keep the original launch flags, health check and shutdown; observe its process for memory.
    subprocess_module = runtime.subprocess
    launch = subprocess_module.Popen
    original_lock, original_name = runtime.LOCK, runtime.MODEL
    processes = []

    def observe_launch(*args, **kwargs):
        process = launch(*args, **kwargs)
        processes.append(process)
        return process

    runtime.LOCK, runtime.MODEL = lock, lock["model"]["name"]
    subprocess_module.Popen = observe_launch
    try:
        with runtime.server(log, port=port, threads=threads, model_path=model, server_path=binary) as client:
            yield client, processes[0].pid, lock
    finally:
        subprocess_module.Popen = launch
        runtime.LOCK, runtime.MODEL = original_lock, original_name


def summarize(records):
    summary = {}
    for split in ("dev", "holdout"):
        rows = [r for r in records if r["split_first_seen"] == split]
        if not rows:
            continue
        good = [r for r in rows if not r.get("request_error")]
        summary[split] = {"requests": len(rows), "request_errors": len(rows) - len(good),
                          "finish_reasons": {reason: sum(r["finish_reason"] == reason for r in rows)
                                             for reason in sorted({r["finish_reason"] for r in rows})}}
        if good:
            seconds = sum(r["wall_seconds"] for r in good)
            summary[split].update({
                "mean_request_seconds": fmean(r["wall_seconds"] for r in good),
                "median_request_seconds": median(r["wall_seconds"] for r in good),
                "total_request_seconds": seconds,
                "input_tokens": sum(r["input_tokens"] for r in good),
                "output_tokens": sum(r["output_tokens"] for r in good),
                "output_tokens_per_wall_second": sum(r["output_tokens"] for r in good) / seconds,
            })
    return summary


def capture(args):
    record, rows = load_frozen()
    decode = record["decode"]
    rows = [r for r in rows if args.split == "all" or r["split_first_seen"] == args.split]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    known = jsonl(args.output) if args.resume and args.output.exists() else []
    existing = {r["request_sha256"]: r for r in known}
    expected = {r["request_sha256"]: r for r in rows}
    if len(existing) != len(known) or set(existing) - set(expected):
        raise ValueError("Existing capture includes repeated or unexpected request keys")
    started = time.perf_counter()
    suffix = ".resume.server.log" if known else ".server.log"
    with traced_server(args.lock, args.output.with_suffix(suffix), args.port, args.threads,
                       args.model, args.server) as (client, pid, lock):
        ready = time.perf_counter()
        name = lock["model"]["name"]
        if any(r["model"] != name or r["notice"] != expected[key]["notice"] for key, r in existing.items()):
            raise ValueError("Existing capture differs from frozen prompts or model")
        with args.output.open("a" if args.resume else "x", encoding="utf-8", newline="\n") as output:
            for index, row in enumerate(rows, 1):
                if row["request_sha256"] in existing:
                    continue
                start = time.perf_counter()
                try:
                    completion = client.chat(decode["system"], row["user"], decode["max_tokens"],
                                             decode["grammar"], cache_prompt=decode["cache_prompt"])
                except (OSError, ValueError, KeyError, IndexError) as error:
                    completion = {"model": name, "response": None, "finish_reason": "request_error",
                                  "input_tokens": None, "output_tokens": None,
                                  "request_error": f"{type(error).__name__}: {error}",
                                  "wall_seconds": round(time.perf_counter() - start, 6)}
                sample = windows_peak_rss(pid)
                result = {key: value for key, value in row.items() if key != "user"}
                result.update(completion)
                result["server_peak_working_set_bytes"] = sample
                output.write(json.dumps(result, ensure_ascii=False) + "\n")
                output.flush()
                print(f"{index}/{len(rows)} {row['split_first_seen']} {result['finish_reason']} "
                      f"{result['wall_seconds']:.3f}s {result['output_tokens']} tokens", flush=True)
    all_rows = jsonl(args.output)
    memory = [r["server_peak_working_set_bytes"] for r in all_rows if r["server_peak_working_set_bytes"] is not None]
    summary = {"model": name, "model_sha256": lock["model"]["sha256"],
               "request_sha256": record["requests_sha256"], "platform": platform.platform(),
               "processor": platform.processor(), "logical_cores": os.cpu_count(), "threads": args.threads,
               "startup_wall_seconds_including_hash_checks": round(ready - started, 6),
               "this_run_wall_seconds": round(time.perf_counter() - started, 6),
               "maximum_server_peak_working_set_bytes": max(memory) if memory else None,
               "by_split": summarize(all_rows)}
    args.output.with_suffix(".runtime.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, default=HERE / "runtime-lock.json")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--server", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8757)
    parser.add_argument("--threads", type=int, choices=(1, 2), default=2)
    parser.add_argument("--split", choices=("all", "dev", "holdout"), default="all")
    parser.add_argument("--resume", action="store_true")
    capture(parser.parse_args())
