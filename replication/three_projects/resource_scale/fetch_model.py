"""Download the pinned public Qwen weights in verified, resumable ranges."""

import argparse
import hashlib
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "runtime-lock.json").read_text(encoding="utf-8"))["model"]
CHUNK_BYTES = 8 << 20


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def fetch(destination, workers):
    if destination.exists() and digest(destination) == CONFIG["sha256"]:
        print(f"Verified existing model: {destination}", flush=True)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    parts_dir = destination.with_suffix(".ranges")
    parts_dir.mkdir(exist_ok=True)
    size = CONFIG["bytes"]

    def download(index):
        start = index * CHUNK_BYTES
        final = min(start + CHUNK_BYTES, size) - 1
        expected = final - start + 1
        part = parts_dir / f"{index:03}.part"
        if part.exists() and part.stat().st_size == expected:
            return part
        for attempt in range(6):
            try:
                request = urllib.request.Request(
                    CONFIG["url"], headers={"Range": f"bytes={start}-{final}"},
                )
                with urllib.request.urlopen(request, timeout=25) as response:
                    wanted = f"bytes {start}-{final}/{size}"
                    if response.status != 206 or response.headers.get("Content-Range") != wanted:
                        raise ValueError(f"Unexpected range: {response.status}, {response.headers.get('Content-Range')}")
                    content = response.read()
                if len(content) != expected:
                    raise ValueError(f"Unexpected byte count: {len(content)}")
                part.write_bytes(content)
                print(f"Range {index}: {len(content):,} bytes", flush=True)
                return part
            except (OSError, ValueError) as error:
                if attempt == 5:
                    raise
                print(f"Retry range {index}: {type(error).__name__}: {error}", flush=True)
                time.sleep(attempt + 1)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(download, range((size + CHUNK_BYTES - 1) // CHUNK_BYTES)))
    partial = destination.with_suffix(".partial")
    with partial.open("wb") as stream:
        for part in parts:
            stream.write(part.read_bytes())
    if digest(partial) != CONFIG["sha256"]:
        raise ValueError(f"SHA-256 mismatch. Inspect cached ranges in {parts_dir}")
    partial.replace(destination)
    for part in parts:
        part.unlink()
    parts_dir.rmdir()
    print(f"Verified {destination}: {size} bytes, {CONFIG['sha256']}", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=HERE / CONFIG["filename"])
    cli.add_argument("--workers", type=int, choices=range(1, 9), default=8)
    args = cli.parse_args()
    fetch(args.output, args.workers)
