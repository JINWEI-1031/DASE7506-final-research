"""Collect CPU-only generations from the frozen blinded request bank."""

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import Request, ProxyHandler, build_opener


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BANK = HERE.parent / "blinded_models"
SOURCE = ROOT / "three_projects"
SERVER = SOURCE / "language_cpu" / "llama-b12864" / "llama-server.exe"
WEIGHTS = SOURCE / "resource_scale" / "models" / "qwen2.5-1.5b-instruct-q4_k_m.gguf"
WEIGHTS_SHA256 = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
SEED = 7506
CONTEXT = 2048
ALIAS = "local-qwen2.5-1.5b-instruct-q4_k_m"
OPENER = build_opener(ProxyHandler({}))


def jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def sha256(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def write_json(path, row):
    path.write_text(json.dumps(row, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def get_json(url, body=None, timeout=60):
    data = json.dumps(body, separators=(",", ":")).encode() if body is not None else None
    request = Request(url, data=data, headers={"Content-Type": "application/json"})
    with OPENER.open(request, timeout=timeout) as response:
        return json.load(response)


def wait_until_ready(process, url, logfile):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and process.poll() is None:
        try:
            if get_json(url + "/health", timeout=1)["status"] == "ok":
                return
        except URLError:
            time.sleep(0.25)
    raise RuntimeError(f"Could not load local server (exit {process.poll()}).\n" + logfile.read_text(errors="replace")[-6000:])


def check_port(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", port))


def source_requests(panel):
    if panel == "main":
        path = BANK / "requests.jsonl"
        lock = json.loads((BANK / "lock.json").read_text(encoding="utf-8"))["sha256"]
        digest = lock[path.name]
        count = 48
    else:
        path = BANK / "stress" / "stress_requests.jsonl"
        text = json.loads((path.parent / "stress_lock.json").read_text(encoding="utf-8"))
        digest = text["sha256"][path.name]
        count = 16
    if sha256(path) != digest:
        raise RuntimeError(f"Frozen request file checksum failed: {path}")
    rows = [row for row in jsonl(path) if row["provider"] == "qwen"]
    if len(rows) != count or len({(row["contract"], row["arm"]) for row in rows}) != count:
        raise RuntimeError(f"Unexpected frozen request count: {path}")
    return path, rows


def action_schema(messages, reverse=False):
    legal = json.loads(messages[1]["content"])["legal_actions"]
    if reverse:
        legal.reverse()
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "legal_action", "strict": True,
            "schema": {"type": "object", "properties": {"action": {"type": "string", "enum": legal}},
                       "required": ["action"], "additionalProperties": False},
        },
    }


def local_body(base, mode):
    body = {key: base[key] for key in ("messages", "temperature", "max_tokens")}
    body.update(model=ALIAS, seed=SEED)
    if mode == "json_object":
        body["response_format"] = base["response_format"]
    elif mode in SCHEMA_PROTOCOLS:
        body["response_format"] = action_schema(body["messages"], reverse=mode == "action_schema_reverse")
    return body


SCHEMA_PROTOCOLS = {"action_schema": "action_schema", "action_schema_reverse": "schema_order"}


def action_schema_lock(frozen, mode):
    bodies = [local_body(row["body"], mode) for row in frozen]
    canonical = json.dumps(bodies, sort_keys=True, separators=(",", ":")).encode()
    return {"schema_request_bodies_sha256": hashlib.sha256(canonical).hexdigest(),
            "request_count": len(bodies), "source_requests_sha256": sha256(BANK / "requests.jsonl"),
            "weights_sha256": WEIGHTS_SHA256, "protocol_sha256": sha256(HERE / f"{SCHEMA_PROTOCOLS[mode]}_protocol.md")}


def collect(url, input_rows, panel, mode, resume):
    suffix = f"{panel}_{mode}"
    output = HERE / f"raw_{suffix}.jsonl"
    count = 0
    if resume:
        previous = jsonl(output)
        if len(previous) >= len(input_rows) or not output.read_bytes().endswith(b"\n"):
            raise ValueError("Expected an incomplete newline-terminated response ledger")
        for row, original in zip(previous, input_rows):
            if (row["contract"], row["arm"], row["source_request_sha256"], row["request"]) != (
                original["contract"], original["arm"], original["request_sha256"], local_body(original["body"], mode)
            ) or row["response"]["model"] != ALIAS:
                raise ValueError("The existing responses do not match the frozen request prefix")
        count = len(previous)
    elif output.exists():
        raise FileExistsError(f"Use a new filename or remove the prior capture: {output}")
    with output.open("a" if resume else "x", encoding="utf-8", newline="\n") as stream:
        for index, original in enumerate(input_rows[count:], count + 1):
            body = local_body(original["body"], mode)
            response = get_json(url + "/v1/chat/completions", body)
            row = {
                "contract": original["contract"], "arm": original["arm"],
                "source_request_sha256": original["request_sha256"],
                "captured_at_utc": now(), "request": body, "response": response,
            }
            stream.write(json.dumps(row, sort_keys=True) + "\n")
            stream.flush()
            choice = response["choices"][0]
            print(suffix, index, original["contract"], original["arm"], repr(choice["message"]["content"]), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panels", nargs="+", choices=("main", "stress"), default=["main"])
    parser.add_argument("--modes", nargs="+", choices=("json_object", "unconstrained", *SCHEMA_PROTOCOLS), default=["json_object"])
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--port", type=int, default=18768)
    parser.add_argument("--freeze-action-schema", action="store_true")
    parser.add_argument("--freeze-schema-order", action="store_true")
    parser.add_argument("--resume", action="store_true", help="Continue one validated partial ledger in its original order")
    args = parser.parse_args()
    if sha256(WEIGHTS) != WEIGHTS_SHA256:
        raise RuntimeError("Qwen2.5 weight checksum does not match the archived checkpoint")
    run_inputs = {panel: source_requests(panel) for panel in args.panels}
    if args.freeze_action_schema or args.freeze_schema_order:
        mode = "action_schema" if args.freeze_action_schema else "action_schema_reverse"
        schema_lock = HERE / f"{SCHEMA_PROTOCOLS[mode]}_lock.json"
        if args.panels != ["main"] or schema_lock.exists() or (HERE / f"raw_main_{mode}.jsonl").exists():
            raise FileExistsError("Action schema design was already frozen or collected")
        write_json(schema_lock, {"frozen_at_utc": now(), **action_schema_lock(run_inputs["main"][1], mode)})
        return
    for mode in (m for m in args.modes if m in SCHEMA_PROTOCOLS):
        schema_lock = HERE / f"{SCHEMA_PROTOCOLS[mode]}_lock.json"
        locked = json.loads(schema_lock.read_text(encoding="utf-8"))
        if args.panels != ["main"] or any(locked[k] != v for k, v in action_schema_lock(run_inputs["main"][1], mode).items()):
            raise ValueError("Action-schema rerun does not match its freeze")
    command = [str(SERVER), "--model", str(WEIGHTS), "--alias", ALIAS,
               "--host", "127.0.0.1", "--port", str(args.port), "--n-gpu-layers", "0",
               "--threads", str(args.threads), "--threads-batch", str(args.threads),
               "--parallel", "1", "--ctx-size", str(CONTEXT), "--no-context-shift", "--no-warmup"]
    url = f"http://127.0.0.1:{args.port}"
    meta = {
        "started_at_utc": now(), "machine": platform.platform(), "logical_cpu_count": os.cpu_count(),
        "llama_cpp_version": subprocess.run([str(SERVER), "--version"], capture_output=True, check=True,
                                            text=True, creationflags=subprocess.CREATE_NO_WINDOW).stderr.strip(),
        "command": [str(SERVER.relative_to(ROOT)), "--model", str(WEIGHTS.relative_to(ROOT)), *command[3:]],
        "weights_sha256": WEIGHTS_SHA256, "server_executable_sha256": sha256(SERVER),
        "source_files_sha256": {str(path.relative_to(ROOT)): sha256(path) for path, _ in run_inputs.values()},
        "seed": SEED, "temperature": 0, "max_tokens": 96, "panels": args.panels, "modes": args.modes,
    }
    metadata_file = HERE / ("capture_" + "_".join(args.panels + args.modes) + ".json")
    if args.resume:
        if len(args.panels) != 1 or len(args.modes) != 1:
            raise ValueError("Resume requires one panel and one mode")
        earlier = json.loads(metadata_file.read_text(encoding="utf-8"))
        fields = ("command", "weights_sha256", "server_executable_sha256", "source_files_sha256", "seed", "temperature", "max_tokens")
        if any(earlier[key] != meta[key] for key in fields):
            raise ValueError("Resume runtime or inputs differ from the original capture")
        output = HERE / f"raw_{args.panels[0]}_{args.modes[0]}.jsonl"
        meta["initial_session"] = earlier
        meta["resumed_prefix_rows"] = len(jsonl(output))
        meta["resumed_prefix_sha256"] = sha256(output)
    check_port(args.port)
    with tempfile.TemporaryDirectory(prefix="local-qwen-paper-") as temp:
        logfile = Path(temp) / "llama-server.log"
        with logfile.open("wb") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                wait_until_ready(process, url, logfile)
                meta["server_properties"] = get_json(url + "/props")
                if meta["server_properties"]["model_alias"] != ALIAS:
                    raise RuntimeError("The responding loopback server does not have the expected model alias")
                write_json(metadata_file, meta)
                for panel, (_, rows) in run_inputs.items():
                    for mode in args.modes:
                        collect(url, rows, panel, mode, args.resume)
            finally:
                process.terminate()
                process.wait(timeout=15)
    meta["completed_at_utc"] = now()
    write_json(metadata_file, meta)


if __name__ == "__main__":
    main()
