"""Reproduce the original and combined fixed-price results from both ledgers."""
from collections import Counter
from pathlib import Path
from statistics import mean
import argparse
import csv
import json

import deepseek_resume as continuation
from design import rows, verify
from score import HOSTED_LEDGER, ROOT, report, score_model


def report_combined(local_path):
    original, condition_rows, pair_rows = report(local_path)
    added_requests = continuation.verify_continuation()
    added_claims = rows(continuation.ATTEMPTS)
    added_records = rows(continuation.RECORDS)
    status = json.loads(continuation.SESSION.read_bytes())
    requested_order = [request["body_sha256"] for request in added_requests]
    dispatched = list(dict.fromkeys(claim["body_sha256"] for claim in added_claims))
    if dispatched != requested_order[:len(dispatched)]:
        raise ValueError("Continuation dispatch sequence differs from its frozen order")
    fields = ("provider", "contract", "arm", "request_sha256", "body_sha256", "attempt", "attempted_at_utc")
    claims_id = [tuple(entry[k] for k in fields) for entry in added_claims]
    response_id = [tuple(entry[k] for k in fields) for entry in added_records]
    if response_id != claims_id[:len(response_id)]:
        raise ValueError("Continuation responses do not match their dispatch claims")
    if (status["provider"] != "deepseek" or status["requests_attempted"] != len(dispatched)
            or status["responses_received"] != sum(r["status"] == "received" for r in added_records)
            or status["retries_used"] != len(added_claims) - len(dispatched)):
        raise ValueError("Continuation status and the acquisition ledgers disagree")
    if any(added["provider"] != "deepseek" for added in (*added_claims, *added_records)):
        raise ValueError("Continuation has a result or claim outside DeepSeek")
    cases, _, hosted, diagnostics = verify()
    combined_deepseek, deepseek_conditions, deepseek_pairs = score_model(
        "deepseek", cases, [r for r in hosted if r["provider"] == "deepseek"],
        [r for r in rows(HOSTED_LEDGER) if r["provider"] == "deepseek"] + added_records,
        diagnostics, hosted=True, claims=[
            r for r in rows(ROOT / "hosted_attempts.jsonl") if r["provider"] == "deepseek"
        ] + added_claims,
    )
    original["original_hosted_models"] = {p: original["models"][p].copy() for p in ("deepseek", "qwen")}
    original["models"]["deepseek"].update(combined_deepseek)
    added_coordinates = {(r["contract"], r["arm"]) for r in added_requests}
    add_rows = [r for r in deepseek_conditions if (r["contract"], r["arm"]) in added_coordinates]
    losses = [r["utility_loss"] for r in add_rows if r["utility_loss"] is not None]
    original["deepseek_continuation"] = {
        **status, "assigned_conditions": len(added_coordinates), "scorable_conditions": len(losses),
        "correct_conditions": sum(r["correct"] is True for r in add_rows),
        "mean_utility_loss_scorable": mean(losses) if losses else None,
        "condition_status_counts": dict(sorted(Counter(r["status"] for r in add_rows).items())),
        "lock": json.loads(continuation.LOCK.read_bytes()),
    }
    output_conditions = deepseek_conditions + [r for r in condition_rows if r["model"] != "deepseek"]
    for row in output_conditions:
        row["capture_stage"] = ("deepseek_continuation" if row["model"] == "deepseek" and
                                (row["contract"], row["arm"]) in added_coordinates else (
                                    "original_hosted" if row["model"] in ("deepseek", "qwen") else "local"
                                ))
    return original, output_conditions, deepseek_pairs + [r for r in pair_rows if r["model"] != "deepseek"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", type=Path, help="path to the local raw JSONL capture")
    cli.add_argument("--out", type=Path, help="folder for result tables")
    command = cli.parse_args()
    result, conditions, pairs = report_combined(command.local)
    if not command.out:
        print(json.dumps(result, sort_keys=True, indent=2))
        return
    command.out.mkdir(parents=True, exist_ok=True)
    (command.out / "results.json").write_bytes((json.dumps(result, sort_keys=True, indent=2) + "\n").encode())
    for name, records in (("conditions.csv", conditions), ("pairs.csv", pairs)):
        with (command.out / name).open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)


if __name__ == "__main__":
    main()
