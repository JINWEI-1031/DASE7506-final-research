"""Validate and independently score the frozen primary bank offline."""

from collections import Counter, defaultdict
import json
from math import isclose
from statistics import mean

from design import ACTIONS, PROVIDERS, ROOT, digest, encode, read_rows, verify
from run import FATAL, RETRY_CAP, TRANSIENT, score


RECORD_FIELDS = {
    "provider", "request_sha256", "requested_model", "contract", "arm", "endpoint",
    "captured_at_utc", "http_status", "provider_request_id", "error_class", "status",
    "returned_model", "response_id", "usage", "finish_reason", "content", "refusal", "action",
}


def checked_record(row, request, response_ids):
    if row.keys() - RECORD_FIELDS:
        raise ValueError("Acquisition record contains fields outside the response schema")
    if any(row[field] != request[field] for field in ("provider", "contract", "arm")):
        raise ValueError("Acquisition record coordinates differ from the frozen request")
    if row["requested_model"] != request["body"]["model"]:
        raise ValueError("Acquisition record model differs from the frozen request")
    usage = row.get("usage")
    if usage is not None:
        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if type(usage.get(field)) is not int or usage[field] < 0:
                raise ValueError("Provider token counts must be nonnegative integers")
        if usage["prompt_tokens"] + usage["completion_tokens"] != usage["total_tokens"]:
            raise ValueError("Provider token counts do not add up")
    if row.get("response_id"):
        response_key = (row["provider"], row["response_id"])
        if response_key in response_ids:
            raise ValueError("Duplicate response ID within a provider")
        response_ids.add(response_key)
    if row["status"] == "scorable":
        if row["http_status"] != 200 or row["finish_reason"] != "stop" or row.get("refusal"):
            raise ValueError("Scorable record does not contain a completed decision")
        legal = json.loads(request["body"]["messages"][1]["content"])["legal_actions"]
        decision = json.loads(row["content"], object_pairs_hook=list)
        if (not row.get("response_id") or not row.get("returned_model")
                or decision != [("action", row["action"])] or row["action"] not in legal):
            raise ValueError("Scorable record does not contain one legal action")


def checked_ledger(requests, rows):
    requests_by_hash = {request["request_sha256"]: request for request in requests}
    attempts = defaultdict(list)
    response_ids = set()
    blocked = set()
    failed_transport = {}
    for row in rows:
        request_hash = row["request_sha256"]
        request = requests_by_hash.get(request_hash)
        if request is None or digest(encode(request["body"])) != request_hash:
            raise ValueError("Acquisition record references an unknown request body")
        provider = row["provider"]
        if provider in blocked:
            raise ValueError("Provider was called after a terminal HTTP error")
        if provider in failed_transport and failed_transport[provider] != request_hash:
            raise ValueError("Provider was called on a different request after a transport failure")
        checked_record(row, request, response_ids)
        previous = attempts[request_hash]
        if previous and (len(previous) != 1 or (
                previous[0].get("http_status") not in TRANSIENT
                and previous[0]["status"] != "transport_error")):
            raise ValueError("Unexpected retry of a frozen request")
        previous.append(row)
        if row.get("http_status") in FATAL:
            blocked.add(provider)
        if row["status"] == "transport_error":
            failed_transport[provider] = request_hash
        else:
            failed_transport.pop(provider, None)
    retry_count = len(rows) - len(attempts)
    if retry_count > RETRY_CAP:
        raise ValueError("Acquisition exceeded the frozen shared retry budget")
    return attempts, retry_count


def outcomes(cases, actions):
    result = {}
    for stratum in ("notice", "tariff"):
        selected = [case for case in cases if case["stratum"] == stratum]
        regret_20mills, interactions = [], []
        correct = completed = all_correct = 0
        patterns = Counter()
        for case in selected:
            expected, observed = [], []
            misses = []
            for condition in case["conditions"]:
                early = ACTIONS[condition["snapshot"]["seat"]]
                expected.append("E" if condition["delta_20mills"] > 0 else "W")
                action = actions.get((case["contract"], condition["arm"]))
                observed.append("?" if action is None else "E" if action == early else "W")
                if action is not None:
                    matched = expected[-1] == observed[-1]
                    correct += matched
                    misses.append(0 if matched else abs(condition["delta_20mills"]))
            regret_20mills.extend(misses)
            if len(misses) == 4:
                completed += 1
                all_correct += expected == observed
                patterns["".join(observed)] += 1
                if stratum == "notice":
                    interactions.append(sum(1 if target == "E" else -1
                                            for target, actual in zip(expected, observed) if actual == "E") / 2)
        result[stratum] = {
            "assigned_contracts": len(selected),
            "assigned_corners": 4 * len(selected),
            "observed_corners": len(regret_20mills),
            "correct_corners": correct,
            "complete_contracts": completed,
            "all_corners_correct": all_correct,
            "mean_regret_observed": mean(regret_20mills) / 20000 if regret_20mills else None,
            "mean_signed_interaction_complete": mean(interactions) if interactions else None,
            "complete_action_patterns": dict(patterns),
        }
    return result


def audit():
    cases, requests, verification = verify()
    records_file = ROOT / "records.jsonl"
    rows = read_rows(records_file) if records_file.exists() else []
    attempts, retries = checked_ledger(requests, rows)
    saved = json.loads((ROOT / "new_results.json").read_bytes())
    if saved["verification"] != verification or saved["network_attempts_recorded"] != len(rows):
        raise ValueError("Acquisition summary differs from frozen requests or ledger counts")
    recomputed = score(cases, rows)
    audited = {}
    for provider in PROVIDERS:
        summary = saved["models"][provider]
        if {k: v for k, v in summary.items() if k != "credential_present"} != {
                k: v for k, v in recomputed[provider].items() if k != "credential_present"}:
            raise ValueError(f"{provider} summary differs from a fresh offline replay")
        actions = {(row["contract"], row["arm"]): row["action"]
                   for row in (records[-1] for records in attempts.values())
                   if row["provider"] == provider and row["status"] == "scorable"}
        independent = outcomes(cases, actions)
        for stratum, data in independent.items():
            for key, expected in summary["strata"][stratum].items():
                got = data[key]
                equal = (isinstance(got, (int, float)) and isclose(expected, got, abs_tol=1e-12)
                         if isinstance(expected, float) else expected == got)
                if not equal:
                    raise ValueError(f"{provider} {stratum} {key} differs from independent scoring")
        audited[provider] = {
            **{k: v for k, v in summary.items() if k not in ("credential_present", "strata")},
            "strata": independent,
        }
    return {"verification": verification, "provider_attempts": len(rows), "distinct_requests": len(attempts),
            "retries": retries, "ledger_sha256": digest(records_file.read_bytes()) if rows else None,
            "models": audited}


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
