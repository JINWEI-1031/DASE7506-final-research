"""Score hosted and local fixed-price decisions from the frozen prompts."""
from collections import Counter
from pathlib import Path
import argparse
import csv
import json
from statistics import mean

from design import ACTIONS, PROVIDERS, ROOT, rows, verify

LOCAL = "local-qwen2.5-1.5b-instruct-q4_k_m"
HOSTED_LEDGER = ROOT / "hosted_records.jsonl"
HOSTED_SESSION = ROOT / "hosted_session.json"


def read_optional(path):
    return rows(path) if path.is_file() else []


def parse_action(record, legal):
    if record is None:
        return None, "no_attempt"
    if record.get("http_status") != 200:
        return None, record.get("status", "transport_error")
    response = record.get("response")
    if not isinstance(response, dict) or not response.get("id") or not response.get("model"):
        return None, "invalid_provider_envelope"
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return None, "invalid_provider_envelope"
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        return None, "invalid_provider_envelope"
    finish = choice.get("finish_reason")
    if message.get("refusal") or finish == "content_filter":
        return None, "refusal"
    if finish != "stop":
        return None, "truncated" if finish == "length" else "incomplete_decision"
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        return None, "empty_decision"
    try:
        pairs = json.loads(content, object_pairs_hook=list)
    except (TypeError, ValueError):
        return None, "invalid_action_json"
    # Reject duplicate keys, array-shaped imitations, extra fields and illegal moves.
    if content.lstrip().startswith("{") and isinstance(pairs, list) and len(pairs) == 1:
        key, value = pairs[0]
        if key == "action" and value in legal:
            return value, "scorable"
    return None, "invalid_action_json"


def index_records(records, requests, model, hosted):
    allowed = {(r["contract"], r["arm"], r["request_sha256"]): r for r in requests}
    index, attempts = {}, Counter()
    for record in records:
        key = tuple(record.get(field) for field in ("contract", "arm", "request_sha256"))
        expected = allowed.get(key)
        if expected is None:
            raise ValueError(f"Unknown archived coordinate for {model}: {key}")
        attempts[key] += 1
        if hosted:
            if (record["body_sha256"] != expected["body_sha256"] or record["attempt"] != attempts[key]
                    or record["requested_model"] != expected["body"]["model"]
                    or record["endpoint"] != PROVIDERS[model]["endpoint"]
                    or attempts[key] > 2
                    or attempts[key] > 1 and index[key]["status"] not in {"http_transient", "transport_error"}):
                raise ValueError(f"Unexpected hosted attempt for {model}: {key}")
        elif attempts[key] != 1 or record.get("model") != LOCAL:
            raise ValueError(f"Unexpected local attempt for {model}: {key}")
        index[key] = record
    return index, attempts


def score_model(model, cases, requests, records, diagnostics, hosted, claims=None):
    detail = {(r["contract"], r["arm"]): r for r in diagnostics["conditions"]}
    hashes = {(r["contract"], r["arm"]): r["request_sha256"] for r in requests}
    actual, attempts = index_records(records, requests, model, hosted)
    claimed = set()
    if claims is not None:
        for claim in claims:
            key = tuple(claim[field] for field in ("contract", "arm", "request_sha256"))
            number = claim["attempt"]
            if (hashes.get(key[:2]) != key[2] or claim["body_sha256"] != next(
                        r["body_sha256"] for r in requests if (r["contract"], r["arm"]) == key[:2])
                    or number not in (1, 2) or (key, number) in claimed):
                raise ValueError(f"Unexpected hosted claim for {model}: {key}")
            claimed.add((key, number))
        for key, times in attempts.items():
            if any((key, number) not in claimed for number in range(1, times + 1)):
                raise ValueError(f"Hosted response without an attempt claim for {model}: {key}")
    else:
        claimed = {(key, number) for key, times in attempts.items() for number in range(1, times + 1)}
    rows_by_condition, pair_rows, complete, fully_correct = [], [], 0, 0
    aliases = Counter()
    for case in cases:
        contract = case["contract"]
        grouped = {}
        for c in case["conditions"]:
            arm = c["arm"]
            key = contract, arm, hashes[contract, arm]
            record = actual.get(key)
            legal = c["snapshot"]["legal_actions"]
            action, status = parse_action(record, legal)
            if (key, attempts[key] + 1) in claimed:
                action, status = None, "capture_interrupted"
            received = record is not None and record.get("http_status") == 200 and isinstance(record.get("response"), dict)
            response_model = record["response"].get("model") if received else None
            if response_model:
                aliases[response_model] += 1
            delta = detail[contract, arm]["incremental_gain"]
            row = {
                "model": model, "contract": contract, "arm": arm, "seat": c["snapshot"]["seat"],
                "level": c["level"], "layout": c["layout"], "optimal_action": c["oracle"],
                "observed_action": action, "status": status, "attempted": (key, 1) in claimed,
                "received": received, "correct": None if action is None else action == c["oracle"],
                "incremental_gain": delta, "utility_loss": None if action is None else (
                    0.0 if action == c["oracle"] else abs(delta)
                ),
            }
            rows_by_condition.append(row)
            grouped[c["level"], c["layout"]] = row
        if all(row["observed_action"] is not None for row in grouped.values()):
            complete += 1
            fully_correct += all(row["correct"] for row in grouped.values())
        for mode, paired, endpoints in [
            *[("flip", layout, (("low", layout), ("high", layout))) for layout in (0, 1)],
            *[("stable", level, ((level, 0), (level, 1))) for level in ("low", "high")],
        ]:
            first, second = (grouped[endpoint] for endpoint in endpoints)
            a, b = first["observed_action"], second["observed_action"]
            if a is None or b is None:
                outcome = "missing_endpoint"
            elif mode == "stable":
                outcome = "retained" if a == b else "changed"
            elif first["correct"] and second["correct"]:
                outcome = "correct_flip"
            elif a == b:
                outcome = "always_wait" if a == "wait" else "always_early"
            else:
                outcome = "reverse_flip"
            pair_rows.append({"model": model, "contract": contract, "seat": first["seat"],
                              "mode": mode, "matched_on": paired, "first_arm": first["arm"],
                              "second_arm": second["arm"], "first_action": a, "second_action": b,
                              "outcome": outcome})
    flip = Counter(row["outcome"] for row in pair_rows if row["mode"] == "flip")
    stable = Counter(row["outcome"] for row in pair_rows if row["mode"] == "stable")
    losses = [row["utility_loss"] for row in rows_by_condition if row["utility_loss"] is not None]
    result = {
        "assigned_conditions": len(rows_by_condition),
        "attempted_conditions": sum(row["attempted"] for row in rows_by_condition),
        "attempts": len(claimed),
        "received_conditions": sum(row["received"] for row in rows_by_condition),
        "scorable_conditions": len(losses),
        "correct_conditions": sum(row["correct"] is True for row in rows_by_condition),
        "condition_status_counts": dict(sorted(Counter(row["status"] for row in rows_by_condition).items())),
        "returned_model_counts": dict(sorted(aliases.items())),
        "assigned_templates": len(cases),
        "complete_templates": complete,
        "missing_templates": len(cases) - complete,
        "complete_all_correct_templates": fully_correct,
        "complete_template_accuracy": fully_correct / complete if complete else None,
        "assigned_reversal_pairs": sum(flip.values()),
        "scorable_reversal_pairs": sum(flip.values()) - flip["missing_endpoint"],
        "both_correct_reversal_pairs": flip["correct_flip"],
        "reverse_flips": flip["reverse_flip"],
        "reversal_pair_outcomes": dict(sorted(flip.items())),
        "assigned_stability_pairs": sum(stable.values()),
        "scorable_stability_pairs": sum(stable.values()) - stable["missing_endpoint"],
        "stable_choices": stable["retained"],
        "stability_pair_outcomes": dict(sorted(stable.items())),
        "mean_utility_loss_scorable": mean(losses) if losses else None,
        "mean_utility_loss_all_assigned": mean(losses) if len(losses) == len(rows_by_condition) else None,
    }
    return result, rows_by_condition, pair_rows


def report(local_path):
    cases, requests, hosted_requests, diagnostics = verify()
    hosted_records = read_optional(HOSTED_LEDGER)
    hosted_claims = read_optional(ROOT / "hosted_attempts.jsonl")
    data = {"design": diagnostics, "models": {}}
    if HOSTED_SESSION.is_file():
        data["hosted_session"] = json.loads(HOSTED_SESSION.read_bytes())
    condition_rows, pairs = [], []
    for provider, settings in PROVIDERS.items():
        result, detail, comparisons = score_model(
            provider, cases, [r for r in hosted_requests if r["provider"] == provider],
            [r for r in hosted_records if r["provider"] == provider], diagnostics,
            hosted=True, claims=[r for r in hosted_claims if r["provider"] == provider],
        )
        result["requested_model"] = settings["model"]
        result["provider_documented_name"] = settings["documented_name"]
        result["provider_source"] = settings["source"]
        result["endpoint"] = settings["endpoint"]
        data["models"][provider] = result
        condition_rows.extend(detail)
        pairs.extend(comparisons)
    if local_path is not None:
        result, detail, comparisons = score_model(
            LOCAL, cases, requests, rows(local_path), diagnostics, hosted=False,
        )
        data["models"][LOCAL] = result
        condition_rows.extend(detail)
        pairs.extend(comparisons)
    return data, condition_rows, pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path, help="path to the local raw JSONL capture")
    parser.add_argument("--out", type=Path, help="folder for result tables")
    command = parser.parse_args()
    result, conditions, pairs = report(command.local)
    if command.out:
        command.out.mkdir(parents=True, exist_ok=True)
        (command.out / "results.json").write_bytes(
            (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
        )
        for filename, records in (("conditions.csv", conditions), ("pairs.csv", pairs)):
            with (command.out / filename).open("w", encoding="utf-8", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=list(records[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(records)
    else:
        print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
