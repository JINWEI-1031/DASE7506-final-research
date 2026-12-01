"""Verify or acquire the explicitly authorized held-out direct-action panel."""

import argparse
from collections import Counter
import json
import os

from cohort_design import PROVIDERS, ROOT, rows, verify
from retry import endpoint
from run import FATAL, append, collect, credential

LEDGER = ROOT / "provider_records.jsonl"


def checked_records(requests):
    expected = {request["request_sha256"]: request for request in requests}
    records = rows(LEDGER) if LEDGER.exists() else []
    seen = set()
    for record in records:
        request_hash = record["request_sha256"]
        request = expected.get(request_hash)
        if request is None or request_hash in seen:
            raise SystemExit("The provider ledger contains unknown or duplicate request hashes.")
        if any(record[key] != request[key] for key in ("provider", "contract", "arm")):
            raise SystemExit("The provider ledger identity does not match the frozen request.")
        seen.add(request_hash)
    return records, seen


def acquire(requests, records, seen):
    settings = {provider: value.copy() for provider, value in PROVIDERS.items()}
    settings["qwen"]["endpoint"] = endpoint(os.environ.get("QWEN_API_REGION", "").strip(),
                                            os.environ.get("QWEN_WORKSPACE_ID", "").strip())
    keys = {provider: credential(value) for provider, value in settings.items()}
    stop = {row["provider"] for row in records
            if row.get("http_status") in FATAL or row["status"] == "transport_error"}
    for request in requests:
        provider = request["provider"]
        if provider in stop or not keys[provider] or request["request_sha256"] in seen:
            continue
        record = collect(request, settings[provider], keys[provider])
        append(LEDGER, record)
        if record.get("http_status") in FATAL or record["status"] == "transport_error":
            stop.add(provider)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--verify-only", action="store_true")
    mode.add_argument("--collect", action="store_true")
    args = cli.parse_args()
    _, requests = verify()
    records, seen = checked_records(requests)
    if args.collect:
        acquire(requests, records, seen)
        records, _ = checked_records(requests)
    print(json.dumps(
        {"requests": dict(Counter(request["provider"] for request in requests)),
         "recorded": {provider: dict(Counter(row["status"] for row in records if row["provider"] == provider))
                      for provider in PROVIDERS},
         "json_schema": {"action": "a single legal action"},
         "max_output_tokens_per_request": 96, "retries": 0}, indent=2
    ))


if __name__ == "__main__":
    main()
