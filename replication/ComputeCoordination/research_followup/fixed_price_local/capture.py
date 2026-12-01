"""Collect and verify the CPU-only Qwen run on the locked fixed-price panel."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.request import Request


HERE = Path(__file__).resolve().parent
BANK = HERE.parent / "fixed_price"
ARCHIVE = HERE.parent / "local_qwen_paper"
CONTROL = HERE.parent / "prompt_clarity" / "freeze.json"
sys.path.insert(0, str(ARCHIVE))
import run as local

MANIFEST = HERE / "request_manifest.json"
REQUESTS = HERE / "requests.jsonl"
CAPTURE = HERE / "capture.json"
ATTEMPTS = HERE / "attempts.jsonl"
RESPONSES = HERE / "raw_responses.jsonl"
RUNTIME_FIELDS = ("weights_sha256", "server_executable_sha256", "llama_cpp_version")
PROP_FIELDS = ("build_info", "model_alias", "model_ftype", "total_slots", "chat_template", "default_generation_settings")
TIMEOUT_SECONDS = 90


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def replace_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes((json.dumps(value, indent=2, sort_keys=True) + "\n").encode())
    temporary.replace(path)


def append_record(stream, record):
    stream.write(encode(record) + b"\n")
    stream.flush()
    os.fsync(stream.fileno())


def plan():
    control = read_json(CONTROL)
    sources = {name: local.sha256(BANK / name) for name in ("lock.json", "cases.jsonl", "requests.jsonl")}
    frozen = read_json(BANK / "lock.json")["sha256_lf"]
    for name in ("cases.jsonl", "requests.jsonl"):
        if digest((BANK / name).read_bytes().replace(b"\r\n", b"\n")) != frozen[name]:
            raise ValueError(f"Shared panel file differs from its freeze: {name}")
    if control["seed"] != local.SEED:
        raise ValueError("Runtime helper disagrees with the archived inference seed")
    rows = local.jsonl(BANK / "requests.jsonl")
    if len(rows) != 32 or len({(row["contract"], row["arm"]) for row in rows}) != 32:
        raise ValueError("Expected 32 distinct frozen contexts")
    prepared = []
    for ordinal, row in enumerate(rows, start=1):
        messages = row["messages"]
        if digest(encode(messages)) != row["request_sha256"]:
            raise ValueError(f"Invalid shared message digest for request {ordinal}")
        if (len(messages) != 2 or [item["role"] for item in messages] != ["system", "user"]
                or messages[0]["content"].count(control["replacement"]["explicit"]) != 1):
            raise ValueError(f"Unexpected message roles or action instruction in request {ordinal}")
        body = local.local_body({
            "messages": messages, "temperature": control["temperature"], "max_tokens": control["max_tokens"],
            "response_format": {"type": "json_object"},
        }, "json_object")
        prepared.append({
            "ordinal": ordinal, "contract": row["contract"], "arm": row["arm"],
            "request_sha256": row["request_sha256"], "request_body_sha256": digest(encode(body)),
            "request": body,
        })
    design = {
        "shared_file_sha256": sources, "collector_sha256": local.sha256(Path(__file__)),
        "archived_control_sha256": local.sha256(CONTROL), "archived_runtime_helper_sha256": local.sha256(ARCHIVE / "run.py"),
        "archived_server_properties_sha256": local.sha256(ARCHIVE / "capture_main_json_object.json"),
        "request_count": len(prepared), "model": local.ALIAS, "seed": control["seed"],
        "temperature": control["temperature"], "max_tokens": control["max_tokens"],
        "response_format": {"type": "json_object"}, "runtime_arguments": control["runtime_arguments"],
        "timeout_seconds": TIMEOUT_SECONDS, "attempts_per_context": 1,
        **{key: control[key] for key in RUNTIME_FIELDS},
    }
    return design, prepared


def freeze():
    if any(path.exists() for path in (MANIFEST, REQUESTS, CAPTURE, ATTEMPTS, RESPONSES)):
        raise FileExistsError("The local study already has a freeze or capture")
    design, rows = plan()
    with REQUESTS.open("xb") as stream:
        for row in rows:
            stream.write(encode(row) + b"\n")
    replace_json(MANIFEST, {**design, "frozen_at_utc": local.now(), "request_ledger_sha256": local.sha256(REQUESTS)})


def locked_plan():
    design, rows = plan()
    manifest = read_json(MANIFEST)
    expected = {**design, "frozen_at_utc": manifest["frozen_at_utc"], "request_ledger_sha256": local.sha256(REQUESTS)}
    if manifest != expected or local.jsonl(REQUESTS) != rows:
        raise ValueError("Local manifest does not match frozen requests, settings and artifacts")
    return manifest, rows


def check_runtime(manifest):
    for path, key in ((local.WEIGHTS, "weights_sha256"), (local.SERVER, "server_executable_sha256")):
        if local.sha256(path) != manifest[key]:
            raise ValueError(f"Local runtime file differs from archived checksum: {path}")
    result = subprocess.run([str(local.SERVER), "--version"], capture_output=True, check=True,
                            text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.stderr.strip() != manifest["llama_cpp_version"]:
        raise ValueError("llama.cpp version differs from the archived control")


def available_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def request_id(row):
    return {key: row[key] for key in ("ordinal", "contract", "arm", "request_sha256", "request_body_sha256")}


def post(url, body):
    request = Request(url + "/v1/chat/completions", data=encode(body), headers={"Content-Type": "application/json"})
    response = None
    error = None
    data = None
    status = None
    try:
        with local.OPENER.open(request, timeout=TIMEOUT_SECONDS) as reply:
            status, data = reply.status, reply.read()
        response = json.loads(data)
        if not isinstance(response, dict):
            raise ValueError("Expected a JSON response object")
    except HTTPError as failure:
        status, data = failure.code, failure.read()
        error = {"type": type(failure).__name__, "message": str(failure)}
    except (URLError, OSError, ValueError) as failure:
        response = None
        error = {"type": type(failure).__name__, "message": str(failure)}
    try:
        body_utf8 = data.decode("utf-8") if data is not None else None
        body_base64 = None
    except UnicodeDecodeError:
        body_utf8 = None
        body_base64 = base64.b64encode(data).decode("ascii")
    return {"http_status": status, "response": response, "response_body_utf8": body_utf8,
            "response_body_base64": body_base64, "error": error}


def index_records(rows):
    attempts = local.jsonl(ATTEMPTS) if ATTEMPTS.exists() else []
    results = local.jsonl(RESPONSES) if RESPONSES.exists() else []
    if len(results) > len(attempts) or len(attempts) > len(rows):
        raise ValueError("Attempt and response ledgers have incompatible row counts")
    for row, attempt in zip(rows, attempts):
        if request_id(row) != request_id(attempt):
            raise ValueError("Attempt ledger does not match the frozen request order")
    for attempt, record in zip(attempts, results):
        if (request_id(attempt) != request_id(record) or record["model"] != local.ALIAS
                or attempt["started_at_utc"] != record["started_at_utc"]):
            raise ValueError("Response ledger does not match the attempt ledger")
        if record["error"] is None:
            if (record["http_status"] != 200 or record["response_body_utf8"] is None
                    or record["response_body_base64"] is not None
                    or json.loads(record["response_body_utf8"]) != record["response"]
                    or record["response"].get("model") != local.ALIAS
                    or record["response"].get("system_fingerprint") != "b12864-2924a0e26"):
                raise ValueError("Invalid successful HTTP archive or unexpected model fingerprint")
    return attempts, results


def capture():
    manifest, rows = locked_plan()
    check_runtime(manifest)
    attempts, results = index_records(rows)
    if len(attempts) != len(results):
        raise ValueError("An already issued request lacks its terminal outcome. A second attempt is disallowed.")
    metadata = read_json(CAPTURE) if CAPTURE.exists() else {"manifest_sha256": local.sha256(MANIFEST), "sessions": []}
    if metadata["manifest_sha256"] != local.sha256(MANIFEST) or metadata.get("completed_at_utc"):
        raise ValueError("Capture does not match this freeze or is already complete")
    if len(results) < len(rows):
        capture_remaining(manifest, rows[len(results):], metadata)
    attempts, results = index_records(rows)
    metadata.update(completed_at_utc=local.now(), attempts_sha256=local.sha256(ATTEMPTS),
                    raw_sha256=local.sha256(RESPONSES), attempted=len(attempts), received=len(results),
                    request_errors=sum(row["error"] is not None for row in results))
    replace_json(CAPTURE, metadata)


def capture_remaining(manifest, pending, metadata):
    port = available_port()
    local.check_port(port)
    args = [str(port) if x == "<loopback-port>" else x for x in manifest["runtime_arguments"]]
    command = [str(local.SERVER), "--model", str(local.WEIGHTS), *args]
    endpoint = f"http://127.0.0.1:{port}"
    session = {
        "first_ordinal": pending[0]["ordinal"], "started_at_utc": local.now(), "platform": sys.platform,
        "logical_cpu_count": os.cpu_count(), "python_version": sys.version.split()[0],
        "command": [local.SERVER.relative_to(local.ROOT).as_posix(), "--model",
                    local.WEIGHTS.relative_to(local.ROOT).as_posix(), *args],
        **{key: manifest[key] for key in RUNTIME_FIELDS},
    }
    with tempfile.TemporaryDirectory(prefix="fixed-price-qwen-") as temp:
        logfile = Path(temp) / "llama-server.log"
        with logfile.open("wb") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                local.wait_until_ready(process, endpoint, logfile)
                props = local.get_json(endpoint + "/props")
                archived = read_json(ARCHIVE / "capture_main_json_object.json")["server_properties"]
                session["server_properties"] = {key: props[key] for key in PROP_FIELDS}
                if session["server_properties"] != {key: archived[key] for key in PROP_FIELDS}:
                    raise ValueError("Local server properties differ from the archived control")
                metadata["sessions"].append(session)
                replace_json(CAPTURE, metadata)
                with ATTEMPTS.open("ab") as attempts, RESPONSES.open("ab") as responses:
                    for row in pending:
                        identity = request_id(row)
                        started = local.now()
                        append_record(attempts, {**identity, "started_at_utc": started})
                        result = post(endpoint, row["request"])
                        append_record(responses, {**identity, "model": local.ALIAS, "started_at_utc": started,
                                                  "finished_at_utc": local.now(), **result})
                        print(f"Recorded {row['ordinal']}/{manifest['request_count']} HTTP outcomes", flush=True)
            finally:
                process.terminate()
                process.wait(timeout=15)
    session["finished_at_utc"] = local.now()
    replace_json(CAPTURE, metadata)


def verify():
    manifest, rows = locked_plan()
    attempts, results = index_records(rows)
    metadata = read_json(CAPTURE)
    expected = {
        "manifest_sha256": local.sha256(MANIFEST), "attempts_sha256": local.sha256(ATTEMPTS),
        "raw_sha256": local.sha256(RESPONSES), "attempted": len(attempts), "received": len(results),
        "request_errors": sum(row["error"] is not None for row in results),
    }
    if (len(attempts) != len(results) or len(results) != manifest["request_count"]
            or not metadata.get("completed_at_utc") or any(metadata[key] != value for key, value in expected.items())):
        raise ValueError("Capture coverage or non-model ledger integrity check failed")
    print(f"Verified {len(results)}/{len(rows)} outcomes, {expected['request_errors']} request errors, SHA-256 {expected['raw_sha256']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "capture", "verify"))
    args = parser.parse_args()
    {"freeze": freeze, "capture": capture, "verify": verify}[args.command]()


if __name__ == "__main__":
    main()
