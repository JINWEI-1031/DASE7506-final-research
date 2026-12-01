"""Run the preregistered paired, single-core contention experiment."""

import argparse
import ctypes
import datetime
import gzip
import hashlib
import json
import multiprocessing as mp
import os
import platform
import random
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
LIVE = BASE.parents[1] / "depth_study" / "live"
sys.path.insert(0, str(LIVE))
import run as protocol
from freeze import OFFSETS_MS, job

SEED = 75064103
BLOCKS = 48
CPU_ROUNDS = 600


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def affinity(pid=0):
    if os.name != "nt":
        return sorted(os.sched_getaffinity(pid))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    current = ctypes.c_size_t()
    system = ctypes.c_size_t()
    handle = ctypes.c_void_p(-1)
    if not kernel.GetProcessAffinityMask(handle, ctypes.byref(current), ctypes.byref(system)):
        raise ctypes.WinError(ctypes.get_last_error())
    return [i for i in range(current.value.bit_length()) if current.value & (1 << i)]


def set_affinity(cpus):
    if os.name != "nt":
        os.sched_setaffinity(0, cpus)
    else:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if not kernel.SetProcessAffinityMask(ctypes.c_void_p(-1), ctypes.c_size_t(sum(1 << i for i in cpus))):
            raise ctypes.WinError(ctypes.get_last_error())
    if sorted(cpus) != affinity():
        raise RuntimeError("Process affinity did not take effect")


def child_entry(role, cpu, startup, *args):
    set_affinity([cpu])
    startup.send({"role": role, "pid": os.getpid(), "affinity": affinity()})
    startup.close()
    if role == "worker":
        protocol.worker(*args)
    elif role == "ledger":
        protocol.authority(*args)
    else:
        compete(*args)


def compete(pipe):
    while pipe.poll(90):
        command = pipe.recv()
        if command == "stop":
            break
        assert command == "enable"
        started = time.monotonic()
        cpu_start = time.process_time_ns()
        rounds = 0
        # Start work before signalling readiness so each active trial verifies a real batch.
        digest = hashlib.pbkdf2_hmac("sha256", b"contender", b"independent", CPU_ROUNDS)
        rounds += 1
        pipe.send("running")
        while not pipe.poll():
            if time.monotonic() - started > 5:
                raise TimeoutError("Contender exceeded the five-second per-trial limit")
            digest = hashlib.pbkdf2_hmac("sha256", digest, b"independent", CPU_ROUNDS)
            rounds += 1
        assert pipe.recv() == "disable"
        pipe.send({"batches": rounds, "cpu_ns": time.process_time_ns() - cpu_start,
                   "last_digest": digest.hex()})
    pipe.close()


def design():
    rng = random.Random(SEED)
    for block in range(BLOCKS):
        jobs = {"target": job(rng, 13000, "target"), "owner": job(rng, 9000, "owner")}
        order = [(load, offer) for load in ("quiet", "competing") for offer in ("early", "sham", "late")]
        rng.shuffle(order)
        yield block, jobs, order


def required_recv(conn, seconds=8):
    if not conn.poll(seconds):
        raise TimeoutError("Missing process acknowledgement")
    return conn.recv()


def collect_block(ctx, cpu, block, jobs, order, stream):
    read_jobs, write_jobs = ctx.Pipe(duplex=False)
    read_results, write_results = ctx.Pipe(duplex=False)
    control, child_control = ctx.Pipe()
    load_control, child_load = ctx.Pipe()
    args = [("worker", read_jobs, write_results), ("ledger", child_control, read_results),
            ("competitor", child_load)]
    processes, boots, placements = [], [], []
    try:
        for role, *arguments in args:
            boot_recv, boot_send = ctx.Pipe(duplex=False)
            proc = ctx.Process(target=child_entry, args=(role, cpu, boot_send, *arguments))
            proc.start()
            boot_send.close()
            processes.append(proc)
            boots.append(boot_recv)
        for handle in (read_jobs, write_results, child_control, read_results, child_load):
            handle.close()
        for handle in boots:
            placements.append(required_recv(handle))
        protocol.send(write_jobs, {"type": "job", "trial": "warm", "job": "target",
                                   "version": 1, "token": "", "rounds": 1500,
                                   "key": b"key".hex(), "salt": b"salt".hex(), "fault": "valid"})
        protocol.warmup(control)
        for position, (load, offer) in enumerate(order):
            config = {"type": "trial", "trial": f"{block:02d}-{position:02d}", "position": position,
                      "block": block, "level": "standard", "arm_name": offer, "arm": [offer, 0, 75, "valid"],
                      "jobs": jobs, "offsets_ms": OFFSETS_MS}
            if load == "competing":
                load_control.send("enable")
                assert required_recv(load_control) == "running"
            frame = protocol.run_trial(control, write_jobs, config)
            contender = {"batches": 0, "cpu_ns": 0}
            if load == "competing":
                load_control.send("disable")
                contender = required_recv(load_control)
            record = {"load": load, "placements": placements, "contender": contender, "frame": frame}
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")
            stream.flush()
        protocol.send(control, {"type": "stop"})
        protocol.send(write_jobs, {"type": "stop"})
        load_control.send("stop")
        for proc in processes:
            proc.join(5)
            if proc.exitcode != 0:
                raise RuntimeError(f"Abnormal exit from a trial process: {proc.exitcode}")
    finally:
        for proc in processes:
            if proc.is_alive():
                proc.terminate()
                proc.join(5)
        for handle in [control, write_jobs, load_control, *boots]:
            handle.close()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sources():
    return {str(path.relative_to(BASE.parents[1])).replace("\\", "/"): digest(path)
            for path in [BASE / "PLAN.md", BASE / "capture.py", BASE / "analyze.py",
                         LIVE / "run.py", LIVE / "freeze.py"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    allowed = affinity()
    cpu = max(allowed)
    freeze = {"started_utc": utc_now(), "sources": sources(), "seed": SEED, "blocks": BLOCKS,
              "cpu": cpu, "allowed": allowed, "python": sys.version, "system": platform.platform()}
    (args.output / "freeze.json").write_text(json.dumps(freeze, indent=2), encoding="utf-8")
    ctx = mp.get_context("spawn")
    try:
        set_affinity([cpu])
        with gzip.open(args.output / "frames.jsonl.gz", "xt", encoding="utf-8", newline="\n") as stream:
            for block, jobs, order in design():
                collect_block(ctx, cpu, block, jobs, order, stream)
        (args.output / "completion.json").write_text(json.dumps({"finished_utc": utc_now(),
            "raw_sha256": digest(args.output / "frames.jsonl.gz")}, indent=2), encoding="utf-8")
    finally:
        set_affinity(allowed)


if __name__ == "__main__":
    main()
