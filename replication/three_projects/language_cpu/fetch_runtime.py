"""Download pinned public CPU runtime assets, resuming model ranges if needed."""

import hashlib
import io
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from runtime import HERE, LOCK, digest


def fetch_server():
    config = LOCK["server"]
    executable = HERE / config["executable"]
    if executable.exists() and digest(executable) == config["executable_sha256"]:
        return
    response = requests.get(config["url"], timeout=(15, 60))
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != config["zip_sha256"]:
        raise ValueError("Downloaded llama.cpp ZIP differs from the lock file")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        archive.extractall(executable.parent)


def fetch_model():
    config = LOCK["model"]
    model = HERE / config["filename"]
    if model.exists() and digest(model) == config["sha256"]:
        return
    roots = ("https://huggingface.co/", "https://hf-mirror.com/", "https://www.modelscope.cn/models/")
    routes = [
        root + f"{config['repository']}/resolve/{config['revision'] if i == 0 else 'main'}/{model.name}"
        for i, root in enumerate(roots)
    ]
    partial = Path(str(model) + ".partial")
    chunk_size = 8 << 20
    size = config["bytes"]
    chunks = HERE / ".download-ranges"
    chunks.mkdir(exist_ok=True)
    if partial.exists():
        with partial.open("rb") as existing:
            for offset in range(partial.stat().st_size // chunk_size):
                (chunks / str(offset)).write_bytes(existing.read(chunk_size))

    def download(i):
        start = i * chunk_size
        end = min(start + chunk_size, size) - 1
        expected = end - start + 1
        part = chunks / str(i)
        if part.exists() and part.stat().st_size == expected:
            return part
        for attempt in range(9):
            try:
                with requests.get(
                    routes[(i + attempt) % len(routes)],
                    headers={"Range": f"bytes={start}-{end}"},
                    timeout=(10, 25), stream=True,
                ) as response:
                    wanted = f"bytes {start}-{end}/{size}"
                    if response.status_code != 206 or response.headers.get("Content-Range") != wanted:
                        raise ValueError(f"range mismatch {response.status_code}")
                    part.write_bytes(response.content)
                    if part.stat().st_size != expected:
                        part.unlink()
                        raise ValueError("range has wrong byte count")
                    print(f"Downloaded range {i} ({expected} bytes)", flush=True)
                    return part
            except (requests.RequestException, ValueError):
                if attempt == 8:
                    raise
                time.sleep(0.25 * (attempt + 1))

    with ThreadPoolExecutor(max_workers=6) as workers:
        parts = list(workers.map(download, range((size + chunk_size - 1) // chunk_size)))
    with partial.open("wb") as output:
        for part in parts:
            output.write(part.read_bytes())
    valid = digest(partial) == config["sha256"]
    for part in parts:
        part.unlink()
    chunks.rmdir()
    if not valid:
        partial.unlink()
        raise ValueError("Downloaded model differs from the lock file. Retry will reacquire all ranges.")
    partial.replace(model)


if __name__ == "__main__":
    fetch_server()
    fetch_model()
