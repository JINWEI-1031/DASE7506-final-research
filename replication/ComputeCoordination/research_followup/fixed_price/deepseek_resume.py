"""Freeze and acquire the 13 DeepSeek coordinates that were never dispatched."""
from collections import Counter
from pathlib import Path
from time import sleep
from urllib.request import build_opener
import argparse
import json
import os

from collect import NoRedirect, RETRY_AFTER_LIMIT, RETRY_BUDGET, collect, append, read_credential
from design import PROVIDERS, ROOT, digest, encode, rows, utc_now, verify, write_rows

CONFIG = PROVIDERS["deepseek"]
PREFIX = "deepseek_continuation"
REQUESTS = ROOT / f"{PREFIX}_requests.jsonl"
ATTEMPTS = ROOT / f"{PREFIX}_attempts.jsonl"
RECORDS = ROOT / f"{PREFIX}_records.jsonl"
LOCK = ROOT / f"{PREFIX}_lock.json"
SESSION = ROOT / f"{PREFIX}_session.json"
FAILURE = ROOT / "hosted_failure.json"
LOCKED = ("lock.json", "hosted_attempts.jsonl", "hosted_records.jsonl", "hosted_session.json",
          FAILURE.name, Path(__file__).name, REQUESTS.name, "DEEPSEEK_CONTINUATION.md")


def fresh_requests():
    expected = [r for r in verify()[2] if r["provider"] == "deepseek"]
    prior = [r for r in rows(ROOT / "hosted_attempts.jsonl") if r["provider"] == "deepseek"]
    captures = [r for r in rows(ROOT / "hosted_records.jsonl") if r["provider"] == "deepseek"]
    hashes = [r["body_sha256"] for r in prior]
    if len(expected) != 32 or len(hashes) != 19 or [r["body_sha256"] for r in expected[:19]] != hashes:
        raise ValueError("Original DeepSeek attempts differ from the expected frozen prefix")
    if ([r["body_sha256"] for r in captures] != hashes or any(r["attempt"] != 1 for r in prior)
            or Counter(r["http_status"] for r in captures) != {200: 19}):
        raise ValueError("Original DeepSeek claims and successful responses did not reconcile")
    return expected[19:]


def hashes():
    return {p: digest((ROOT / p).read_bytes().replace(b"\r\n", b"\n")) for p in LOCKED}


def verify_continuation():
    lock = json.loads(LOCK.read_bytes())
    requests = rows(REQUESTS)
    if lock["sha256_lf"] != hashes() or requests != fresh_requests():
        raise ValueError("Continuation archive does not match its freeze")
    return requests


def freeze():
    if any(p.exists() for p in (LOCK, REQUESTS, RECORDS, ATTEMPTS, SESSION)):
        raise FileExistsError("The continuation is already registered")
    write_rows(REQUESTS, fresh_requests())
    LOCK.write_bytes(encode({"frozen_at_utc": utc_now(), "assigned_deepseek_conditions": 13,
                             "sha256_lf": hashes()}) + b"\n")


def acquire():
    requests = verify_continuation()
    if any(p.exists() for p in (RECORDS, ATTEMPTS, SESSION)):
        raise FileExistsError("A continuation acquisition already exists")
    key = read_credential(CONFIG)
    if not key:
        raise SystemExit("No configured DeepSeek credential. Zero requests issued.")
    with ATTEMPTS.open("xb"), RECORDS.open("xb"):
        pass
    summary = {"provider": "deepseek", "state": "completed", "started_at_utc": utc_now(),
               "requests_attempted": 0, "responses_received": 0, "retries_used": 0}
    opener = build_opener(NoRedirect)
    try:
        for request in requests:
            summary["requests_attempted"] += 1
            for attempt in (1, 2):
                claim = {k: request[k] for k in ("contract", "arm", "request_sha256", "provider", "body_sha256")}
                claim.update(attempt=attempt, attempted_at_utc=utc_now())
                append(ATTEMPTS, claim)
                result = collect(opener, request, CONFIG, key, {key}, claim)
                result["finished_at_utc"] = utc_now()
                append(RECORDS, result)
                status = result["status"]
                print(f"deepseek {claim['contract']} {claim['arm']} attempt={attempt} {status} {result['http_status'] or ''}",
                      flush=True)
                if status == "received":
                    summary["responses_received"] += 1
                    break
                delay = result.get("retry_after_seconds")
                retryable = status in {"http_transient", "transport_error"}
                if retryable and attempt == 1 and summary["retries_used"] < RETRY_BUDGET and (
                        delay is None or delay <= RETRY_AFTER_LIMIT):
                    summary["retries_used"] += 1
                    sleep(max(2, delay or 0))
                    continue
                if retryable or status in {"http_permanent", "sensitive_echo"}:
                    summary.update(state=status, terminal_http_status=result["http_status"])
                break
            if summary["state"] != "completed":
                break
    except BaseException:
        summary["state"] = "interrupted"
        raise
    finally:
        summary["ended_at_utc"] = utc_now()
        with SESSION.open("xb") as target:
            target.write(encode(summary) + b"\n")
            target.flush()
            os.fsync(target.fileno())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--acquire", action="store_true")
    command = cli.parse_args()
    if command.freeze:
        freeze()
    elif command.acquire:
        acquire()
    else:
        print(f"{len(verify_continuation())} originally undispatched DeepSeek requests verified.")
