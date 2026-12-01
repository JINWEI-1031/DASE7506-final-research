"""Freeze and collect a paired Qwen3.8 Flash thinking-mode pilot."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

ROOT = Path(__file__).resolve().parent
STUDY = ROOT.parents[1]
sys.path.insert(0, str(ROOT.parent))
from capture import ENDPOINT, MODEL, NoRedirect, encode, frozen_requests

SEED = "7506-qwen-thinking-pilot-v1"
OPTIONS = {
    "model": MODEL, "temperature": 0.6, "top_p": 0.95, "max_completion_tokens": 2048,
    "stream": True, "stream_options": {"include_usage": True},
    "response_format": {"type": "text"},
}
SETS = {
    "information": ("cases.jsonl", {"switch": 6, "wait_control": 1, "early_control": 1},
                    ("joint_a", "joint_b")),
    "cost_transfer": ("cost_transfer/cases.jsonl",
                      dict.fromkeys(("low_cross", "high_cross", "always_early", "always_wait"), 1),
                      ("0", "1", "2")),
}
RETRYABLE = {429, 500, 502, 503, 504}
BLOCKING = {400, 401, 402, 403, 404}


def rank(*components):
    return sha256("|".join((SEED, *components)).encode("utf-8")).hexdigest()


def make_freeze():
    originals = {(panel, original["case"]): original
                 for panel, original, _, _ in frozen_requests(STUDY)}
    selected = []
    sources = {}
    for panel, (relative, quotas, _) in SETS.items():
        path = STUDY / relative
        data = path.read_bytes()
        lock = json.loads((path.parent / "lock.json").read_bytes())
        hashes = lock.get("files_sha256", lock.get("sha256"))
        if sha256(data).hexdigest() != hashes[path.name]:
            raise ValueError(f"Case file differs from freeze: {path}")
        sources[relative] = hashes[path.name]
        request_file = (Path(relative).parent / "requests.jsonl").as_posix()
        sources[request_file] = hashes["requests.jsonl"]
        cases = [json.loads(line) for line in data.splitlines() if line.strip()]
        for seat in ("owner", "receiver"):
            for profile, quota in quotas.items():
                eligible = sorted((case for case in cases if (case["seat"], case["profile"]) ==
                                   (seat, profile)),
                                  key=lambda case: rank("select", panel, seat, profile, case["case"]))
                if len(eligible) < quota:
                    raise ValueError(f"Insufficient frozen cases for {panel}/{seat}/{profile}.")
                selected.extend({"panel": panel, "template": case["case"], "seat": seat,
                                 "profile": profile} for case in eligible[:quota])
    selected.sort(key=lambda item: rank("schedule", item["panel"], item["template"]))
    batches, metadata = [], []
    for item in selected:
        panel, template = item["panel"], item["template"]
        cases = sorted((f"{template}-{world}" for world in SETS[panel][2]),
                       key=lambda name: rank("prompt", panel, name))
        first_thinking = rank("arm", panel, template)[0] in "01234567"
        for index, case in enumerate(cases):
            source = originals[panel, case]
            legal = json.loads(source["body"]["messages"][1]["content"])["legal_actions"]
            thinking_first = first_thinking ^ bool(index % 2)
            batch = []
            for thinking in (thinking_first, not thinking_first):
                body = dict(source["body"], **OPTIONS, enable_thinking=thinking)
                del body["thinking"], body["max_tokens"]
                payload = encode(body)
                entry = {"panel": panel, "case": case, "template": template, "thinking": thinking,
                         "source_request_hash": source["request_hash"],
                         "request_hash": sha256(payload).hexdigest()}
                metadata.append(entry)
                batch.append((entry, payload, legal))
            batches.append(batch)
    if (len(selected), len(batches), len(metadata),
            len({item["request_hash"] for item in metadata})) != (24, 56, 112, 112):
        raise ValueError("Unexpected selection or duplicate request hash.")
    return {
        "seed": SEED, "endpoint": ENDPOINT, "request_options": OPTIONS,
        "source_sha256": sources, "templates": selected, "requests": metadata,
        "workers": 4, "max_attempts": 2, "request_timeout_seconds": 90,
    }, batches


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(encode(value) + b"\n")
    temporary.replace(path)


def safe_usage(usage):
    names = {"prompt_tokens", "completion_tokens", "total_tokens", "reasoning_tokens",
             "cached_tokens", "text_tokens", "cache_creation_input_tokens"}
    details = {"completion_tokens_details", "prompt_tokens_details"}
    return {key: value if key in names else safe_usage(value)
            for key, value in usage.items()
            if (key in names and type(value) is int and value >= 0)
            or (key in details and isinstance(value, dict))}


def parse_stream(stream, record, legal):
    content, complete = [], False
    first_error = None
    for line in stream:
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if payload == b"[DONE]":
            complete = True
            break
        chunk = json.loads(payload)
        if chunk.get("error"):
            first_error = "Provider stream error"
            break
        if chunk.get("id"):
            if record.get("id") not in (None, chunk["id"]):
                first_error = "Completion ID changed within stream"
                break
            record["id"] = chunk["id"]
        if chunk.get("model"):
            if record.get("returned_model") not in (None, chunk["model"]):
                first_error = "Returned model changed within stream"
                break
            record["returned_model"] = chunk["model"]
        if isinstance(chunk.get("usage"), dict):
            record["usage"] = safe_usage(chunk["usage"])
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            visible = delta.get("content")
            if isinstance(visible, str):
                content.append(visible)
            if choice.get("finish_reason") is not None:
                record["finish_reason"] = choice["finish_reason"]
    record["content"] = "".join(content)
    if first_error:
        return dict(record, status="error", error=first_error)
    if not complete:
        return dict(record, status="error", error="Stream did not finish")
    if record.get("returned_model") != MODEL or not record.get("id"):
        return dict(record, status="error", error="Unexpected provider model or completion ID")
    if record.get("finish_reason") != "stop":
        return dict(record, status="invalid", error="Non-stop finish")
    try:
        decision = json.loads(record["content"])
    except ValueError:
        decision = None
    if isinstance(decision, dict) and set(decision) == {"action"} and decision["action"] in legal:
        return dict(record, status="valid", action=decision["action"])
    return dict(record, status="invalid", error="Invalid decision JSON or illegal action")


def capture_one(task, key):
    meta, payload, legal = task
    opener = build_opener(NoRedirect)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "Accept": "text/event-stream"}
    start = monotonic()
    record = dict(meta, requested_model=MODEL, endpoint=ENDPOINT,
                  captured_at_utc=datetime.now(timezone.utc).isoformat(),
                  status="error", prior_capture_status=[], content="", usage=None,
                  finish_reason=None, returned_model=None, id=None, provider_request_id=None)
    for attempt in (1, 2):
        record["attempts"] = attempt
        try:
            with opener.open(Request(ENDPOINT, data=payload, headers=headers), timeout=90) as stream:
                record["provider_request_id"] = (stream.headers.get("X-Request-Id")
                                                 or stream.headers.get("X-DashScope-Request-Id"))
                record = parse_stream(stream, record, legal)
            break
        except HTTPError as error:
            status = error.code
            error.close()
            if status in RETRYABLE and attempt == 1:
                record["prior_capture_status"].append(f"HTTP {status}")
                sleep(2)
                continue
            record["http_status"] = status
            record["error"] = f"HTTP {status}"
            break
        except (URLError, OSError, HTTPException):
            record["error"] = "Transport error"
            break
        except (ValueError, TypeError, AttributeError):
            record["error"] = "Malformed provider stream"
            break
    return dict(record, elapsed_ms=round((monotonic() - start) * 1000))


def self_test():
    chunks = [
        {"id": "probe", "model": MODEL, "choices": [{"delta": {"reasoning_content": "drop me",
                                                                "content": None}}]},
        {"id": "probe", "model": MODEL, "choices": [{"delta": {"content": '{"action":'}}]},
        {"id": "probe", "model": MODEL, "choices": [{"delta": {"content": '"wait"}'},
                                                       "finish_reason": "stop"}]},
        {"id": "probe", "model": MODEL, "choices": [],
         "usage": {"completion_tokens": 23, "completion_tokens_details": {"reasoning_tokens": 17,
                                                                         "reasoning_content": "drop me"}}},
    ]

    def simulate():
        stream = BytesIO(b"".join(b"data: " + encode(chunk) + b"\n\n" for chunk in chunks)
                         + b"data: [DONE]\n\n")
        result = parse_stream(stream, {}, ["wait", "ask"])
        assert b"drop me" not in encode(result)
        assert result["usage"]["completion_tokens_details"]["reasoning_tokens"] == 17
        return result

    assert simulate()["action"] == "wait"
    chunks[2]["choices"][0]["finish_reason"] = "length"
    truncated = simulate()
    assert truncated["status"] == "invalid" and truncated["finish_reason"] == "length"
    assert "action" not in truncated
    chunks[2]["choices"][0]["finish_reason"] = "stop"
    chunks[2]["choices"][0]["delta"]["content"] = '"illegal"}'
    assert simulate()["status"] == "invalid"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--capture", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        print("Offline stream tests passed.")
        return 0
    manifest, pairs = make_freeze()
    path = ROOT / "freeze.json"
    if args.freeze and not path.exists():
        write_json(path, manifest)
    if json.loads(path.read_bytes()) != manifest:
        raise ValueError("Thinking pilot manifest differs from deterministic freeze.")
    print(f"Verified {len(manifest['templates'])} templates, {len(pairs)} prompts and "
          f"{len(manifest['requests'])} request bodies.", flush=True)
    if not args.capture:
        return 0

    output = ROOT / "raw"
    output.mkdir(exist_ok=True)
    pending = []
    for pair in pairs:
        missing = []
        for task in pair:
            meta = task[0]
            dest = output / f"{meta['request_hash']}.json"
            if dest.exists():
                record = json.loads(dest.read_bytes())
                if any(record.get(key) != value for key, value in meta.items()):
                    raise ValueError(f"Capture metadata differs: {dest}")
            else:
                missing.append(task)
        if missing:
            pending.append(missing)
    if not pending:
        print("All 112 request receipts already exist.", flush=True)
        return 0
    key = os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        parser.error("Set DASHSCOPE_API_KEY before capture.")

    def collect(pair):
        records = []
        for task in pair:
            receipt = capture_one(task, key)
            write_json(output / f"{receipt['request_hash']}.json", receipt)
            records.append(receipt)
            if receipt.get("http_status") in BLOCKING:
                break
        return records

    smoke = collect(pending[0])
    counts = Counter(row["status"] for row in smoke)
    if counts["error"]:
        print(f"Initial matched pair capture failed: {next(row['error'] for row in smoke if row['status'] == 'error')}",
              file=sys.stderr, flush=True)
        return 1
    completed = len(smoke)
    with ThreadPoolExecutor(max_workers=manifest["workers"]) as executor:
        futures = [executor.submit(collect, pair) for pair in pending[1:]]
        for future in as_completed(futures):
            if future.cancelled():
                continue
            records = future.result()
            counts.update(row["status"] for row in records)
            completed += len(records)
            if any(row.get("http_status") in BLOCKING for row in records):
                for job in futures:
                    job.cancel()
            if completed % 16 == 0:
                print(f"New receipts {completed}: {dict(counts)}.", flush=True)
    print(f"New receipts {completed}: {dict(counts)}.", flush=True)
    return int(bool(counts["error"]))


if __name__ == "__main__":
    raise SystemExit(main())

