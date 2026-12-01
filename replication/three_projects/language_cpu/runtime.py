"""Reproduce local Qwen inference through a single llama.cpp slot."""

import hashlib
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path


HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "runtime-lock.json").read_text(encoding="utf-8"))
MODEL = LOCK["model"]["name"]


def jsonl(path):
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def write_jsonl(path, records, *, append=False):
    with Path(path).open("a" if append else "w", encoding="utf-8", newline="\n") as output:
        for record in records:
            output.write(json.dumps(record, ensure_ascii=False) + "\n")
            output.flush()


def digest(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


class Client:
    def __init__(self, endpoint):
        self.endpoint = endpoint.rstrip("/")
        self.local = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, route, payload=None, timeout=180):
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint + route, data=body, headers={"Content-Type": "application/json"}
        )
        with self.local.open(request, timeout=timeout) as response:
            return json.load(response)

    def chat(self, system, user, max_tokens, grammar=None, *, cache_prompt=False):
        payload = {
            "model": MODEL,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0,
            "seed": 7506,
            "max_tokens": max_tokens,
            "cache_prompt": cache_prompt,
        }
        if grammar:
            payload["grammar"] = grammar
        started = time.perf_counter()
        data = self.request("/v1/chat/completions", payload)
        choice = data["choices"][0]
        return {
            "model": MODEL,
            "response": choice["message"]["content"],
            "finish_reason": choice["finish_reason"],
            "input_tokens": data["usage"]["prompt_tokens"],
            "output_tokens": data["usage"]["completion_tokens"],
            "wall_seconds": round(time.perf_counter() - started, 6),
        }


@contextmanager
def server(log_path, port=8756, model_path=None, server_path=None, threads=2):
    model = Path(model_path or HERE / LOCK["model"]["filename"])
    executable = Path(server_path or HERE / LOCK["server"]["executable"])
    if digest(model) != LOCK["model"]["sha256"]:
        raise ValueError(f"Model SHA-256 differs from lock file: {model}")
    if digest(executable) != LOCK["server"]["executable_sha256"]:
        raise ValueError(f"Server executable SHA-256 differs from lock file: {executable}")
    args = [
        str(executable), "--model", str(model), "--alias", MODEL,
        "--host", "127.0.0.1", "--port", str(port), "--parallel", "1",
        "--threads", str(threads), "--threads-batch", str(threads), "--n-gpu-layers", "0",
        "--ctx-size", "2048", "--no-warmup",
    ]
    environment = dict(os.environ, OMP_NUM_THREADS=str(threads), MKL_NUM_THREADS=str(threads))
    client = Client(f"http://127.0.0.1:{port}")
    with Path(log_path).open("wb") as log:
        process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=environment)
        try:
            deadline = time.monotonic() + 60
            while True:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"llama-server failed to start. Check {log_path}")
                try:
                    if client.request("/health", timeout=2).get("status") == "ok":
                        break
                except (OSError, urllib.error.URLError):
                    pass
                time.sleep(0.25)
            yield client
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
