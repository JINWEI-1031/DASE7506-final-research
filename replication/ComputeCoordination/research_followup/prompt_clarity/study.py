"""Freeze, collect and score a paired wording-only local-model follow-up."""

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import socket
from statistics import mean
import subprocess
import sys
import tempfile
from urllib.error import HTTPError, URLError


HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parent / "local_qwen_paper"
sys.path.insert(0, str(ARCHIVE))
import run as local
import score as archived_score


OLD = "Return exactly one JSON object containing the key action, with one legal action as its value."
NEW = ("Return exactly one JSON object with exactly one key named action. "
       "Its value must be one legal action. Do not include any other fields.")
BASELINE = ARCHIVE / "raw_main_json_object.jsonl"
BASELINE_CAPTURE = ARCHIVE / "capture_main_json_object.json"
LOCK = HERE / "freeze.json"
CAPTURE = HERE / "capture.json"
RAW = HERE / "raw.jsonl"
RESULTS = HERE / "results.json"
FROZEN_FILES = (
    "study.py", "protocol.md",
    "../blinded_models/cases.jsonl", "../blinded_models/requests.jsonl", "../blinded_models/lock.json",
    "../local_qwen_paper/run.py", "../local_qwen_paper/score.py",
    "../local_qwen_paper/raw_main_json_object.jsonl", "../local_qwen_paper/capture_main_json_object.json",
)
PARSERS = {"strict": "strict", "relaxed": "format_sensitivity"}


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.write_bytes((json.dumps(value, indent=2, sort_keys=True) + "\n").encode())


def body_digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def request_plan():
    _, sources = local.source_requests("main")
    requests = []
    for source, reference in zip(sources, local.jsonl(BASELINE), strict=True):
        coordinates = {"contract": source["contract"], "arm": source["arm"],
                       "source_request_sha256": source["request_sha256"]}
        baseline_body = local.local_body(source["body"], "json_object")
        if any(reference[key] != value for key, value in coordinates.items()) or reference["request"] != baseline_body:
            raise ValueError("Archived request body or row order differs from the original bank")
        body = deepcopy(baseline_body)
        system, user = body["messages"]
        if system["role"] != "system" or user["role"] != "user" or system["content"].count(OLD) != 1:
            raise ValueError("Archived message does not contain exactly one eligible sentence")
        system["content"] = system["content"].replace(OLD, NEW, 1)
        requests.append({**coordinates, "request": body, "request_sha256": body_digest(body)})
    return requests


def design(requests):
    original = read_json(BASELINE_CAPTURE)
    command = original["command"][3:].copy()
    command[command.index("--port") + 1] = "<loopback-port>"
    if command != [
        "--alias", local.ALIAS, "--host", "127.0.0.1", "--port", "<loopback-port>",
        "--n-gpu-layers", "0", "--threads", "4", "--threads-batch", "4", "--parallel", "1",
        "--ctx-size", "2048", "--no-context-shift", "--no-warmup",
    ]:
        raise ValueError("Archived llama.cpp command differs from the intended control")
    for row in requests:
        req = row["request"]
        if (req["model"], req["seed"], req["temperature"], req["max_tokens"], req["response_format"]) != (
            local.ALIAS, 7506, 0, 96, {"type": "json_object"}
        ):
            raise ValueError("Decoding settings differ from the intended control")
    return {
        "replacement": {"archived": OLD, "explicit": NEW},
        "request_count": len(requests),
        "ordered_requests_sha256": body_digest(requests),
        "frozen_file_sha256": {name: local.sha256(HERE / name) for name in FROZEN_FILES},
        "runtime_arguments": command,
        **{field: original[field] for field in (
            "llama_cpp_version", "weights_sha256", "server_executable_sha256", "seed", "temperature", "max_tokens"
        )},
        "build_info": original["server_properties"]["build_info"],
    }


def freeze():
    if any(path.exists() for path in (LOCK, CAPTURE, RAW, RESULTS)):
        raise FileExistsError("Freeze must precede capture and scoring")
    write_json(LOCK, {"frozen_at_utc": local.now(), **design(request_plan())})
    print("Frozen SHA-256", local.sha256(LOCK))


def verified_plan():
    lock = read_json(LOCK)
    requests = request_plan()
    if lock != {"frozen_at_utc": lock["frozen_at_utc"], **design(requests)}:
        raise ValueError("Follow-up freeze does not match its design, code, inputs or request order")
    return lock, requests


def available_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def capture():
    lock, requests = verified_plan()
    if CAPTURE.exists() or RAW.exists():
        raise FileExistsError("A capture is already present")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for path, key in ((local.WEIGHTS, "weights_sha256"), (local.SERVER, "server_executable_sha256")):
        if local.sha256(path) != lock[key]:
            raise ValueError(f"Runtime file differs from archived checksum: {path}")
    version = subprocess.run([str(local.SERVER), "--version"], capture_output=True, check=True,
                             text=True, creationflags=creationflags).stderr.strip()
    if version != lock["llama_cpp_version"]:
        raise ValueError("llama.cpp version differs from the original capture")
    port = available_port()
    local.check_port(port)
    arguments = [str(port) if arg == "<loopback-port>" else arg for arg in lock["runtime_arguments"]]
    command = [str(local.SERVER), "--model", str(local.WEIGHTS), *arguments]
    url = f"http://127.0.0.1:{port}"
    metadata = {
        "freeze_sha256": local.sha256(LOCK), "started_at_utc": local.now(),
        "platform": sys.platform, "windows_version": tuple(sys.getwindowsversion()) if sys.platform == "win32" else None,
        "logical_cpu_count": os.cpu_count(), "command": [
            local.SERVER.relative_to(local.ROOT).as_posix(), "--model",
            local.WEIGHTS.relative_to(local.ROOT).as_posix(), *arguments
        ], "llama_cpp_version": version,
        "weights_sha256": lock["weights_sha256"], "server_executable_sha256": lock["server_executable_sha256"],
    }
    with tempfile.TemporaryDirectory(prefix="prompt-clarity-") as temp:
        logfile = Path(temp) / "llama-server.log"
        with logfile.open("wb") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, creationflags=creationflags)
            try:
                local.wait_until_ready(process, url, logfile)
                props = local.get_json(url + "/props")
                original_props = read_json(BASELINE_CAPTURE)["server_properties"]
                for key in ("build_info", "model_alias", "model_ftype", "total_slots", "chat_template",
                            "default_generation_settings"):
                    if props[key] != original_props[key]:
                        raise ValueError(f"Local inference server property differs from original: {key}")
                metadata["server_properties"] = {key: props[key] for key in (
                    "build_info", "model_alias", "model_ftype", "total_slots", "chat_template",
                    "default_generation_settings",
                )}
                write_json(CAPTURE, metadata)
                with RAW.open("xb") as stream:
                    for index, request in enumerate(requests, start=1):
                        try:
                            response = local.get_json(url + "/v1/chat/completions", request["request"])
                            outcome = {"response": response}
                        except (URLError, TimeoutError, ValueError) as failure:
                            error = {"type": type(failure).__name__, "message": str(failure)}
                            if isinstance(failure, HTTPError):
                                error["http_status"] = failure.code
                                error["response_body"] = failure.read().decode(errors="replace")
                            outcome = {"request_error": error}
                        record = {**request, **outcome, "captured_at_utc": local.now()}
                        stream.write((json.dumps(record, sort_keys=True) + "\n").encode())
                        stream.flush()
                        print(f"Recorded attempt {index}/{len(requests)}", flush=True)
            finally:
                process.terminate()
                process.wait(timeout=15)
    metadata.update(completed_at_utc=local.now(), raw_sha256=local.sha256(RAW))
    write_json(CAPTURE, metadata)


def capture_index(lock, requests):
    evidence = read_json(CAPTURE)
    if evidence["freeze_sha256"] != local.sha256(LOCK) or evidence["raw_sha256"] != local.sha256(RAW):
        raise ValueError("Capture does not match freeze or raw ledger digest")
    runtime = evidence["command"][3:].copy()
    runtime[runtime.index("--port") + 1] = "<loopback-port>"
    if runtime != lock["runtime_arguments"] or any(evidence[key] != lock[key] for key in (
        "weights_sha256", "server_executable_sha256", "llama_cpp_version"
    )):
        raise ValueError("Capture does not match frozen runtime")
    started = datetime.fromisoformat(evidence["started_at_utc"])
    finished = datetime.fromisoformat(evidence["completed_at_utc"])
    if started < datetime.fromisoformat(lock["frozen_at_utc"]):
        raise ValueError("Capture timestamps precede freeze")
    indices = {r["request_sha256"]: i for i, r in enumerate(requests)}
    index = {}
    last = -1
    for row in local.jsonl(RAW):
        position = indices[row["request_sha256"]]
        if position <= last or any(row[key] != value for key, value in requests[position].items()):
            raise ValueError("Captured request mismatches or is out of order")
        last = position
        if not started <= datetime.fromisoformat(row["captured_at_utc"]) <= finished:
            raise ValueError("Response timestamp is outside the capture session")
        if ("response" in row) == ("request_error" in row):
            raise ValueError("Each attempted row must contain either a response or a request error")
        if "response" in row and (
            row["response"].get("model") != local.ALIAS
            or row["response"].get("system_fingerprint") != lock["build_info"]
        ):
            raise ValueError("Unexpected checkpoint or llama.cpp fingerprint in response")
        index[row["contract"], row["arm"]] = row
    return index


def regret(row, action):
    return abs(row["delta_20mills"]) if action != row["oracle"] else 0


def average_loss(regrets):
    return mean(regrets) / 20000 if regrets else None


def pair_metrics(rows, left_field, right_field):
    eligibility = Counter()
    paired = []
    switches = []
    for row in rows:
        left, right = row["original"][left_field], row["explicit"][right_field]
        if left is not None and right is not None:
            eligibility["both"] += 1
            paired.append((regret(row, left), regret(row, right)))
            if left != right:
                switches.append({"contract": row["contract"], "arm": row["arm"],
                                 "original_action": left, "explicit_action": right,
                                 "explicit_matches_oracle": right == row["oracle"]})
        elif left is not None:
            eligibility["original_only"] += 1
        elif right is not None:
            eligibility["explicit_only"] += 1
        else:
            eligibility["neither"] += 1
    return {
        "assigned": len(rows),
        "eligibility": {key: eligibility[key] for key in ("both", "original_only", "explicit_only", "neither")},
        "action_agreement": {"agree": len(paired) - len(switches), "denominator": len(paired)},
        "switches": switches,
        "switched_to_oracle": sum(row["explicit_matches_oracle"] for row in switches),
        "switched_away_from_oracle": sum(not row["explicit_matches_oracle"] for row in switches),
        "mean_regret_original_matched": average_loss([a for a, _ in paired]),
        "mean_regret_explicit_matched": average_loss([b for _, b in paired]),
        "mean_regret_explicit_minus_original_matched": average_loss([b - a for a, b in paired]),
    }


def metrics(rows):
    result = {"assigned": len(rows)}
    for label in ("original", "explicit"):
        corners = [{**row, **row[label]} for row in rows]
        result[label] = {
            "status_counts": dict(Counter(row["format_status"] for row in corners)),
            "missing_request_records": sum(row["format_status"] == "missing_request_record" for row in corners),
            "request_errors": sum(row["format_status"] == "request_error" for row in corners),
            "model_responses": sum(row["observed_response"] for row in corners),
            "finish_reasons": dict(Counter(row["finish_reason"] for row in corners if row["observed_response"])),
            "parsers": {
                parser: {
                    **archived_score.strata_details(corners, field),
                    "ineligible_actions": sum(row[field] is None for row in corners),
                    "fallback_sensitivity": archived_score.invalid_action_sensitivity(corners, field),
                }
                for parser, field in PARSERS.items()
            },
        }
    result["paired"] = {label: pair_metrics(rows, field, field) for label, field in PARSERS.items()}
    result["paired"]["original_relaxed_explicit_strict"] = pair_metrics(rows, PARSERS["relaxed"], PARSERS["strict"])
    return result


def response_outcome(record, legal):
    if record is None or "request_error" in record:
        status = "missing_request_record" if record is None else "request_error"
        return {"observed_response": False, "format_status": status, "strict": None, "format_sensitivity": None}
    return {"observed_response": True, **archived_score.actions(record, legal)}


def score():
    lock, requests = verified_plan()
    records = capture_index(lock, requests)
    baseline = {(row["contract"], row["arm"]): row for row in local.jsonl(BASELINE)}
    cases = {
        (case["contract"], condition["arm"]): (case, condition)
        for case in local.jsonl(local.BANK / "cases.jsonl") for condition in case["conditions"]
    }
    rows = []
    for request in requests:
        key = request["contract"], request["arm"]
        case, condition = cases[key]
        legal = condition["snapshot"]["legal_actions"]
        if legal != json.loads(request["request"]["messages"][1]["content"])["legal_actions"]:
            raise ValueError("Scoring case and request differ in their legal actions")
        rows.append({
            "contract": key[0], "arm": key[1], "stratum": case["stratum"], "oracle": condition["oracle"],
            "delta_20mills": condition["delta_20mills"], "early_baseline": next(a for a in legal if a != "wait"),
            "wait_baseline": "wait",
            "original": response_outcome(baseline[key], legal),
            "explicit": response_outcome(records.get(key), legal),
        })
    groups = {"overall": rows, **{
        stratum: [row for row in rows if row["stratum"] == stratum] for stratum in ("notice", "tariff")
    }}
    results = {"freeze_sha256": local.sha256(LOCK), "raw_sha256": local.sha256(RAW),
               "original_raw_sha256": local.sha256(BASELINE), "corners": rows,
               "groups": {label: metrics(selected) for label, selected in groups.items()}}
    write_json(RESULTS, results)
    print("Scored", len(rows), "assigned conditions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("freeze", "capture", "score"))
    stage = parser.parse_args().stage
    {"freeze": freeze, "capture": capture, "score": score}[stage]()
