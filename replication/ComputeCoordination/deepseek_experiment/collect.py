"""Capture real DeepSeek API choices for the frozen requests."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from evaluate import validate_capture
from study import ENDPOINT, MODEL, ROOT, json_line, verify

RETRIES = 3
TIMEOUT = 35
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


class CaptureError(Exception):
    """Failure label safe to print or retain without provider response bodies."""


def capture_once(request, key):
    body = json_line(request["body"]).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    start = monotonic()
    with urlopen(Request(ENDPOINT, data=body, headers=headers), timeout=TIMEOUT) as response:
        provider = json.load(response)
        request_id = response.headers.get("X-Request-Id")
    choice = provider["choices"][0]
    content = choice["message"]["content"]
    decision = json.loads(content)
    if not isinstance(decision, dict) or set(decision) != {"action"}:
        raise ValueError("Invalid decision shape")
    allowed = json.loads(request["body"]["messages"][1]["content"])["legal_actions"]
    if decision["action"] not in allowed or choice["finish_reason"] != "stop":
        raise ValueError("Invalid action or finish state")
    if provider["model"] != MODEL or not provider["id"]:
        raise CaptureError("Provider model or identity differs from the frozen config")
    usage = provider["usage"]
    if any(type(usage.get(field)) is not int or usage[field] < 0 for field in
           ("prompt_tokens", "completion_tokens", "total_tokens")):
        raise ValueError("Invalid usage fields")
    return {
        "case": request["case"], "request_hash": request["request_hash"],
        "requested_model": MODEL, "returned_model": provider["model"], "id": provider["id"],
        "provider_request_id": request_id, "system_fingerprint": provider.get("system_fingerprint"),
        "provider_created": provider.get("created"),
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": round((monotonic() - start) * 1_000),
        "finish_reason": choice["finish_reason"], "content": content, "action": decision["action"],
        "usage": usage,
    }


def acquire(cache, request, key):
    path = cache / f"{request['request_hash']}.json"
    if path.exists():
        validate_capture(cache, request)
        return "reused"
    errors = []
    for attempt in range(1, RETRIES + 1):
        try:
            raw = capture_once(request, key)
            break
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if status not in TRANSIENT_STATUS:
                raise CaptureError(f"HTTP {status}") from None
            errors.append(f"HTTP {status}")
        except (URLError, TimeoutError, OSError):
            errors.append("transport error")
        except (ValueError, TypeError, KeyError, IndexError, AttributeError):
            errors.append("invalid response")
        if attempt < RETRIES:
            sleep(2 ** attempt)
    else:
        raise CaptureError(", ".join(errors))
    raw["attempts"] = attempt
    raw["prior_capture_status"] = errors
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes((json_line(raw) + "\n").encode("utf-8"))
    temporary.replace(path)
    return "captured"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=6)
    parser.add_argument("--cache", type=Path, default=ROOT / "raw")
    args = parser.parse_args()
    _, requests = verify()
    for request in requests:
        path = args.cache / f"{request['request_hash']}.json"
        if not path.exists():
            continue
        validate_capture(args.cache, request)
    pending = [
        request for request in requests
        if not (args.cache / f"{request['request_hash']}.json").exists()
    ]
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
            request = jobs[job]
            try:
                job.result()
            except CaptureError as exc:
                failures += 1
                print(f"{request['case']}: {exc}", file=sys.stderr, flush=True)
                if str(exc) in {"HTTP 401", "HTTP 402", "HTTP 403"}:
                    for future in jobs:
                        future.cancel()
                    return 1
            if index % 12 == 0 or index == len(pending):
                print(f"Processed {index}/{len(pending)} requests, {failures} failed.", flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
