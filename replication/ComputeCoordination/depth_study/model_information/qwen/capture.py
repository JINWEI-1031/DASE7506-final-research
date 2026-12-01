"""Capture Qwen 3.8 Flash responses for the frozen model-information study."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENDPOINT = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"
MODEL = "qwen3.8-flash"
SOURCES = {"information": (Path("requests.jsonl"), 224),
           "cost_transfer": (Path("cost_transfer/requests.jsonl"), 72)}
RETRYABLE = {408, 429, 500, 502, 503, 504}
FATAL = {400, 401, 402, 403, 404}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode("utf-8")


def frozen_requests(study):
    requests = []
    for panel, (relative, count) in SOURCES.items():
        source = study / relative
        lock = json.loads((source.parent / "lock.json").read_text(encoding="utf-8"))
        data = source.read_bytes()
        if sha256(data).hexdigest() != lock.get("files_sha256", lock.get("sha256"))[source.name]:
            raise ValueError(f"Frozen file hash mismatch: {source}")
        rows = [json.loads(line) for line in data.splitlines() if line.strip()]
        if len(rows) != count or len({row["case"] for row in rows}) != count:
            raise ValueError(f"Wrong frozen request count: {source}")
        for row in rows:
            original = row["body"]
            if sha256(encode(original)).hexdigest() != row["request_hash"]:
                raise ValueError(f"Original request hash mismatch: {row['case']}")
            body = dict(original, model=MODEL, enable_thinking=False)
            if body.pop("thinking") != {"type": "disabled"}:
                raise ValueError(f"Unrecognized thinking setting: {row['case']}")
            payload = encode(body)
            requests.append((panel, row, payload, sha256(payload).hexdigest()))
    if len(requests) != len({request[3] for request in requests}):
        raise ValueError("Duplicate Qwen request body.")
    return requests


def capture_one(request, key):
    panel, source, payload, request_hash = request
    record = {
        "panel": panel, "case": source["case"], "source_request_hash": source["request_hash"],
        "request_hash": request_hash, "requested_model": MODEL, "endpoint": ENDPOINT,
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "error", "prior_capture_status": [],
    }
    opener = build_opener(NoRedirect)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
               "Accept": "application/json"}
    start = monotonic()
    for attempt in range(1, 4):
        record["attempts"] = attempt
        try:
            with opener.open(Request(ENDPOINT, data=payload, headers=headers), timeout=40) as response:
                record["provider_request_id"] = response.headers.get("X-Request-Id") or response.headers.get("X-DashScope-Request-Id")
                provider = json.loads(response.read())
            break
        except HTTPError as error:
            status = error.code
            error.close()
            issue = f"HTTP {status}"
            if status not in RETRYABLE:
                record["error"] = issue
                break
        except (URLError, OSError, HTTPException):
            issue = "Transport error"
        except (ValueError, UnicodeError):
            record["status"] = "invalid"
            record["error"] = "Invalid provider JSON"
            break
        if attempt == 3:
            record["error"] = issue
        else:
            record["prior_capture_status"].append(issue)
            sleep(2 ** attempt)
    else:
        return dict(record, elapsed_ms=round((monotonic() - start) * 1000))

    record["elapsed_ms"] = round((monotonic() - start) * 1000)
    if "error" in record:
        return record
    record["status"] = "invalid"
    if not isinstance(provider, dict):
        return dict(record, error="Unexpected provider envelope")
    record.update(returned_model=provider.get("model"), id=provider.get("id"),
                  provider_created=provider.get("created"), usage=provider.get("usage"),
                  system_fingerprint=provider.get("system_fingerprint"))
    try:
        choice = provider["choices"][0]
        content = choice["message"]["content"]
        record.update(content=content, finish_reason=choice.get("finish_reason"))
        decision = json.loads(content)
        legal = json.loads(source["body"]["messages"][1]["content"])["legal_actions"]
        usage = record["usage"]
        if record["returned_model"] != MODEL or not record["id"]:
            return dict(record, error="Unexpected provider model or response ID")
        if any(type(usage.get(field)) is not int or usage[field] < 0 for field in
               ("prompt_tokens", "completion_tokens", "total_tokens")):
            return dict(record, error="Invalid usage totals")
        if (choice.get("finish_reason") == "stop" and isinstance(decision, dict)
                and set(decision) == {"action"} and decision["action"] in legal):
            return dict(record, status="valid", action=decision["action"])
    except (AttributeError, ValueError, TypeError, KeyError, IndexError):
        pass
    return dict(record, error="Invalid decision or finish state")


def save(result, output):
    path = output / result["panel"] / f"{result['request_hash']}.json"
    temp = path.with_suffix(".tmp")
    temp.write_bytes(encode(result) + b"\n")
    temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=6)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    requests = frozen_requests(args.study)
    print(f"Verified {len(requests)} frozen requests and Qwen request-body hashes.", flush=True)
    if args.dry_run:
        return 0

    pending = []
    for request in requests:
        panel, source, _, request_hash = request
        path = args.output / panel / f"{request_hash}.json"
        if not path.exists():
            pending.append(request)
            continue
        cached = json.loads(path.read_text(encoding="utf-8"))
        if (cached["request_hash"], cached["source_request_hash"], cached["case"],
                cached["requested_model"], cached["panel"]) != (
                request_hash, source["request_hash"], source["case"], MODEL, panel):
            raise ValueError(f"Capture metadata mismatch: {path}")
        if cached["status"] == "error":
            pending.append(request)
    print(f"{len(pending)} requests pending.", flush=True)
    if not pending:
        return 0

    key = os.environ.get("DASHSCOPE_API_KEY")
    if not key:
        parser.error("Set DASHSCOPE_API_KEY before capturing uncached requests.")
    for panel in SOURCES:
        (args.output / panel).mkdir(parents=True, exist_ok=True)

    manifest_path = args.output.parent / "capture_manifest.json"
    manifest = {
        "endpoint": ENDPOINT, "model": MODEL, "temperature": 0,
        "enable_thinking": False, "max_tokens": 96, "response_format": {"type": "json_object"},
        "source_requests": {panel: {"file": relative.as_posix(), "count": count,
                                      "sha256": sha256((args.study / relative).read_bytes()).hexdigest()}
                            for panel, (relative, count) in SOURCES.items()},
        "requests": [
            {"panel": panel, "case": source["case"], "source_request_hash": source["request_hash"],
             "request_hash": request_hash}
            for panel, source, _, request_hash in requests
        ],
    }
    if manifest_path.exists():
        if json.loads(manifest_path.read_bytes()) != manifest:
            raise ValueError(f"Capture manifest differs: {manifest_path}")
    else:
        temporary = manifest_path.with_suffix(".tmp")
        temporary.write_bytes(encode(manifest) + b"\n")
        temporary.replace(manifest_path)

    first = capture_one(pending[0], key)
    save(first, args.output)
    if first["status"] != "valid":
        print(f"Stopped after {first['case']}: {first.get('error')}", file=sys.stderr, flush=True)
        return 1

    incomplete = 0
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        jobs = [executor.submit(capture_one, request, key) for request in pending[1:]]
        for index, future in enumerate(as_completed(jobs), 2):
            if future.cancelled():
                continue
            result = future.result()
            save(result, args.output)
            if result["status"] != "valid":
                incomplete += 1
                print(f"{result['case']}: {result.get('error')}", file=sys.stderr, flush=True)
                if result["error"] in {f"HTTP {status}" for status in FATAL}:
                    for job in jobs:
                        job.cancel()
            if index % 16 == 0 or index == len(pending):
                print(f"Processed {index}/{len(pending)} requests, {incomplete} incomplete.", flush=True)
    return int(bool(incomplete))


if __name__ == "__main__":
    raise SystemExit(main())

