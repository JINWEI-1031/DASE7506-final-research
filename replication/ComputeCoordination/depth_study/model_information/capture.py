"""Capture only missing calls for the frozen information intervention."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import sys

from design import ROOT, verify
from collect import CaptureError, acquire
from evaluate import validate_capture


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "raw")
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=6)
    args = parser.parse_args()
    _, requests = verify()
    pending = []
    for request in requests:
        path = args.cache / f"{request['request_hash']}.json"
        if path.exists():
            validate_capture(args.cache, request)
        else:
            pending.append(request)
    print(f"Frozen requests: {len(requests)}. To capture: {len(pending)}.", flush=True)
    if not pending:
        return 0
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        print("Set DEEPSEEK_API_KEY before capturing uncached requests.", file=sys.stderr)
        return 2
    args.cache.mkdir(parents=True, exist_ok=True)
    try:
        acquire(args.cache, pending[0], key)
    except CaptureError as exc:
        print(f"Capture stopped at {pending[0]['case']}: {exc}", file=sys.stderr)
        return 1
    failures = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        jobs = {executor.submit(acquire, args.cache, request, key): request for request in pending[1:]}
        for index, job in enumerate(as_completed(jobs), 2):
            try:
                job.result()
            except CaptureError as exc:
                failures += 1
                print(f"{jobs[job]['case']}: {exc}", file=sys.stderr, flush=True)
                if str(exc) in {"HTTP 401", "HTTP 402", "HTTP 403"}:
                    for future in jobs:
                        future.cancel()
                    return 1
            if index % 16 == 0 or index == len(pending):
                print(f"Processed {index}/{len(pending)} requests, {failures} failed.", flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
