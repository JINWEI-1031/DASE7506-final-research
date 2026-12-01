"""Acquire the frozen hosted panel once from the official provider endpoints."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import argparse
import json
import os
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from design import PROVIDERS, ROOT, encode, utc_now, verify

ATTEMPTS = ROOT / "hosted_attempts.jsonl"
RECORDS = ROOT / "hosted_records.jsonl"
SESSION = ROOT / "hosted_session.json"
TRANSIENT = {408, 429, 500, 502, 503, 504}
RETRY_BUDGET = 2
RETRY_AFTER_LIMIT = 30
MAX_BYTES = 1_000_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def append(path, record):
    with path.open("ab") as target:
        target.write(encode(record) + b"\n")
        target.flush()
        os.fsync(target.fileno())


def read_credential(settings):
    return next((os.environ[name] for name in settings["env"] if os.environ.get(name, "").strip()), None)


def retry_after(value):
    if not value:
        return None
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, round((parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds() + 0.5))
        except (TypeError, ValueError, OverflowError):
            return None


def collect(opener, request, settings, key, secrets, claim):
    start = utc_now()
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json", "Accept": "application/json"}
    message = Request(settings["endpoint"], data=encode(request["body"]), headers=headers, method="POST")
    record = {**claim, "endpoint": settings["endpoint"], "requested_model": settings["model"],
              "started_at_utc": start, "http_status": None, "response": None}
    try:
        with opener.open(message, timeout=30) as response:
            record["http_status"] = response.status
            request_id = response.headers.get("X-Request-Id") or response.headers.get("X-DashScope-Request-Id")
            if request_id and not any(secret in request_id for secret in secrets):
                record["provider_request_id"] = request_id
            raw = response.read(MAX_BYTES + 1)
        raw_text = raw.decode("utf-8")
        if any(secret in raw_text for secret in secrets):
            return {**record, "status": "sensitive_echo"}
        if len(raw) > MAX_BYTES:
            return {**record, "status": "invalid_provider_envelope"}
        try:
            body = json.loads(raw_text)
        except ValueError:
            return {**record, "status": "invalid_provider_envelope"}
        if any(secret in json.dumps(body, ensure_ascii=False) for secret in secrets):
            return {**record, "status": "sensitive_echo"}
        if not isinstance(body, dict):
            return {**record, "status": "invalid_provider_envelope"}
        return {**record, "status": "received", "response": body, "response_body_utf8": raw_text}
    except HTTPError as error:
        with error:
            return {**record, "http_status": error.code,
                    "status": "http_transient" if error.code in TRANSIENT else "http_permanent",
                    "retry_after_seconds": retry_after(error.headers.get("Retry-After"))}
    except (URLError, OSError, HTTPException) as error:
        return {**record, "status": "transport_error", "error_class": type(getattr(error, "reason", error)).__name__}
    except UnicodeError:
        return {**record, "status": "invalid_provider_envelope"}


def save_session(session):
    temp = SESSION.with_suffix(".tmp")
    temp.write_bytes((json.dumps(session, indent=2, sort_keys=True) + "\n").encode())
    temp.replace(SESSION)


def acquire():
    _, _, requests, _ = verify()
    if any(path.exists() for path in (SESSION, RECORDS, ATTEMPTS)):
        raise SystemExit("An acquisition archive already exists. Offline scoring preserves the original trial.")
    keys = {provider: read_credential(settings) for provider, settings in PROVIDERS.items()}
    if not any(keys.values()):
        raise SystemExit("No configured hosted credentials. Zero requests issued.")
    secrets = set(keys.values()) - {None}
    state = {provider: {"state": "ready" if keys[provider] else "missing_credential", "retries_used": 0,
                        "requests_attempted": 0, "responses_received": 0}
             for provider in PROVIDERS}
    session = {"started_at_utc": utc_now(), "ended_at_utc": None, "providers": state}
    with ATTEMPTS.open("xb"), RECORDS.open("xb"):
        pass
    save_session(session)
    opener = build_opener(NoRedirect)
    pending = set(provider for provider in PROVIDERS if keys[provider])
    try:
        for request in requests:
            provider = request["provider"]
            if provider not in pending:
                continue
            settings, summary = PROVIDERS[provider], state[provider]
            summary["requests_attempted"] += 1
            for attempt in (1, 2):
                claim = {k: request[k] for k in ("contract", "arm", "request_sha256", "provider", "body_sha256")}
                claim.update(attempt=attempt, attempted_at_utc=utc_now())
                append(ATTEMPTS, claim)
                result = collect(opener, request, settings, keys[provider], secrets, claim)
                result["finished_at_utc"] = utc_now()
                append(RECORDS, result)
                status = result["status"]
                print(f"{provider} {claim['contract']} {claim['arm']} attempt={attempt} {status} {result['http_status'] or ''}",
                      flush=True)
                if status == "received":
                    summary["responses_received"] += 1
                    break
                retryable = status in {"http_transient", "transport_error"}
                delay = result.get("retry_after_seconds")
                if retryable and attempt == 1 and summary["retries_used"] < RETRY_BUDGET and (
                        delay is None or delay <= RETRY_AFTER_LIMIT):
                    summary["retries_used"] += 1
                    sleep(max(2, delay or 0))
                    continue
                if retryable or status in {"http_permanent", "sensitive_echo"}:
                    pending.remove(provider)
                    summary.update(state=status, terminal_http_status=result["http_status"])
                break
            save_session(session)
        for provider in pending:
            state[provider]["state"] = "completed"
    finally:
        session["ended_at_utc"] = utc_now()
        save_session(session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--acquire", action="store_true", required=True)
    parser.parse_args()
    acquire()
