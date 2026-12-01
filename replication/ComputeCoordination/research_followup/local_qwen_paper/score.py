"""Score raw generations against frozen answers without any retry or manual repair."""

import argparse
from collections import Counter
import json
import re
from statistics import mean

from run import BANK, HERE, SCHEMA_PROTOCOLS, action_schema_lock, jsonl, local_body, sha256, source_requests, write_json


class Object(list):
    """Keep key order and duplicates, and distinguish objects from arrays."""


def forbidden_constant(text):
    raise ValueError(f"Invalid JSON constant: {text}")


def parse_object(text):
    if not isinstance(text, str):
        return None
    try:
        parsed = json.loads(text, object_pairs_hook=Object, parse_constant=forbidden_constant)
    except ValueError:
        return None
    return parsed if isinstance(parsed, Object) else None


def actions(row, legal):
    choice = row["response"]["choices"][0]
    content = choice["message"]["content"]
    stopped = choice["finish_reason"] == "stop" and not choice["message"].get("refusal")
    parsed = parse_object(content)
    strict = None
    if stopped and parsed and len(parsed) == 1:
        key, value = parsed[0]
        if key == "action" and value in legal:
            strict = value

    sensitivity = None
    if stopped and isinstance(content, str):
        fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, flags=re.DOTALL | re.IGNORECASE)
        candidates = parse_object(fenced[1]) if fenced else parsed
        if candidates is not None:
            values = [value for key, value in candidates if key == "action"]
            if len(values) == 1 and values[0] in legal:
                sensitivity = values[0]

    if strict is not None:
        format_status = "strict"
    elif not stopped:
        format_status = "incomplete_or_refused"
    elif parsed is None:
        format_status = "not_a_json_object"
    elif sum(key == "action" for key, _ in parsed) > 1:
        format_status = "duplicate_action"
    elif sensitivity is not None:
        format_status = "extra_fields"
    else:
        format_status = "missing_or_illegal_action"
    return {"raw_json_object": parsed is not None, "stopped": stopped,
            "finish_reason": choice["finish_reason"], "format_status": format_status,
            "strict": strict, "format_sensitivity": sensitivity}


def strata_details(corners, field):
    per_contract = {}
    for row in sorted(corners, key=lambda item: (item["contract"], item["arm"])):
        per_contract.setdefault(row["contract"], []).append(row)
    contracts = list(per_contract.values())
    patterns = []
    interactions = []
    complete = 0
    for contract in contracts:
        observed = [row[field] for row in contract]
        expected = [row["oracle"] for row in contract]
        pattern = "".join("?" if a is None else "W" if a == "wait" else "E" for a in observed)
        patterns.append(pattern)
        if "?" not in pattern:
            complete += 1
            if contract[0]["stratum"] == "notice":
                interactions.append(sum(1 if target != "wait" else -1 for a, target in zip(observed, expected)
                                        if a != "wait") / 2)
    regret = [abs(row["delta_20mills"]) if row[field] != row["oracle"] else 0
              for row in corners if row[field] is not None]
    cue_disagreements = [row for row in corners if row.get("cue") and row["cue"] != row["oracle"]]
    return {
        "assigned_corners": len(corners), "assigned_templates": len(contracts),
        "eligible_actions": len(regret), "correct_corners": sum(row[field] == row["oracle"] for row in corners),
        "complete_templates": complete,
        "all_correct_templates": sum(all(row[field] == row["oracle"] for row in contract) for contract in contracts),
        "action_patterns": dict(Counter(patterns)),
        "mean_regret_eligible": mean(regret) / 20000 if regret else None,
        "mean_signed_notice_interaction_complete": mean(interactions) if interactions else None,
        "cue_oracle_disagreements": len(cue_disagreements),
        "cue_oracle_disagreements_correct": sum(row[field] == row["oracle"] for row in cue_disagreements),
    }


def invalid_action_sensitivity(corners, field):
    missing = [row for row in corners if row[field] is None]
    eligible_correct = sum(row[field] == row["oracle"] for row in corners)
    realized_regret_20mills = sum(abs(row["delta_20mills"]) for row in corners
                                 if row[field] is not None and row[field] != row["oracle"])
    possible_missing_regret_20mills = sum(abs(row["delta_20mills"]) for row in missing)
    denominator = len(corners)
    return {
        "assigned_corners": denominator,
        "invalid_or_missing_actions": len(missing),
        "without_assigned_fallback": {
            "counterfactual_correct_corners_range": [eligible_correct, eligible_correct + len(missing)],
            "counterfactual_mean_regret_range": [realized_regret_20mills / (denominator * 20000),
                                                 (realized_regret_20mills + possible_missing_regret_20mills)
                                                 / (denominator * 20000)],
        },
        **{label: strata_details([{**row, field: row[field] if row[field] is not None else row[fallback]}
                                 for row in corners], field)
           for label, fallback in (("wait_on_invalid", "wait_baseline"), ("early_on_invalid", "early_baseline"))},
    }


def evaluate(panel, mode, path, partial=False):
    if panel == "main":
        cases_path = BANK / "cases.jsonl"
        lock = BANK / "lock.json"
    else:
        cases_path = BANK / "stress" / "stress_cases.jsonl"
        lock = cases_path.parent / "stress_lock.json"
    if sha256(cases_path) != json.loads(lock.read_text(encoding="utf-8"))["sha256"][cases_path.name]:
        raise ValueError("Frozen scoring case checksum failed")

    request_path, frozen = source_requests(panel)
    if mode in SCHEMA_PROTOCOLS:
        locked = json.loads((HERE / f"{SCHEMA_PROTOCOLS[mode]}_lock.json").read_text(encoding="utf-8"))
        if any(locked[k] != v for k, v in action_schema_lock(frozen, mode).items()):
            raise ValueError("Action-schema inputs do not match their freeze")
    expected = {(original["contract"], original["arm"]): original for original in frozen}
    raw = {}
    for row in jsonl(path):
        key = row["contract"], row["arm"]
        original = expected[key]
        if key in raw or row["source_request_sha256"] != original["request_sha256"]:
            raise ValueError(f"Duplicate or mismatched request: {key}")
        if row["request"] != local_body(original["body"], mode):
            raise ValueError(f"Local request body differs from its frozen inputs: {key}")
        raw[key] = row
    if not partial and raw.keys() != expected.keys():
        raise ValueError(f"{path.name}: {len(raw)}/{len(expected)} responses present")

    corners = []
    for case in jsonl(cases_path):
        for condition in case["conditions"]:
            key = case["contract"], condition["arm"]
            legal = condition["snapshot"]["legal_actions"]
            if legal != json.loads(expected[key]["body"]["messages"][1]["content"])["legal_actions"]:
                raise ValueError(f"Legal actions mismatch: {key}")
            row = {
                **{k: condition[k] for k in ("arm", "oracle", "delta_20mills")},
                "contract": key[0], "stratum": case["stratum"],
                "mechanism": case.get("mechanism"), "cue": condition.get("cue"),
                "observed": key in raw, "strict": None, "format_sensitivity": None, "wait_baseline": "wait",
                "early_baseline": next(a for a in legal if a != "wait"),
                "first_legal_baseline": legal[0],
            }
            if key in raw:
                row.update(actions(raw[key], legal))
                response = raw[key]["response"]
                row["prompt_tokens"] = response["usage"]["prompt_tokens"]
                row["completion_tokens"] = response["usage"]["completion_tokens"]
            corners.append(row)

    groups = {"overall": corners}
    for factor in ("stratum", "mechanism"):
        for value in sorted({row[factor] for row in corners if row[factor] is not None}):
            groups[value] = [row for row in corners if row[factor] == value]
    breakdowns = {
        field: {name: strata_details(selected, field) for name, selected in groups.items()}
        for field in ("strict", "format_sensitivity", "wait_baseline", "early_baseline", "first_legal_baseline")
    }
    fallback_sensitivity = {
        field: {name: invalid_action_sensitivity(selected, field) for name, selected in groups.items()}
        for field in ("strict", "format_sensitivity")
    }
    return {"panel": panel, "raw_sha256": sha256(path), "cases_sha256": sha256(cases_path),
            "requests_sha256": sha256(request_path), "responses": len(raw), "assigned_corners": len(expected),
            "raw_json_objects": sum(row.get("raw_json_object", False) for row in corners),
            "finish_reasons": dict(Counter(row["finish_reason"] for row in corners if row["observed"])),
            "format_statuses": dict(Counter(row["format_status"] for row in corners if row["observed"])),
            "breakdowns": breakdowns, "fallback_sensitivity": fallback_sensitivity, "corners": corners}


def compare_main(standard, standard_field, comparison):
    pairs = list(zip(standard["corners"], comparison["corners"], strict=True))
    if any((left["contract"], left["arm"]) != (right["contract"], right["arm"]) for left, right in pairs):
        raise ValueError("Schema and generic condition coordinates differ")

    def compare(selected):
        both = [(left, right) for left, right in selected
                if left[standard_field] is not None and right["strict"] is not None]
        switched = [(left, right) for left, right in both if left[standard_field] != right["strict"]]
        observed_regret_interpretation = [abs(left["delta_20mills"])
                                          * (int(right["strict"] != right["oracle"]) - int(left[standard_field] != left["oracle"]))
                                          for left, right in both]
        return {
            "assigned_corners": len(selected),
            "both_eligible": len(both),
            "same_action_both_eligible": len(both) - len(switched),
            "switched_to_oracle": sum(right["strict"] == right["oracle"] for _, right in switched),
            "switched_away_from_oracle": sum(left[standard_field] == left["oracle"] for left, _ in switched),
            "switch_coordinates": [[left["contract"], left["arm"]] for left, _ in switched],
            "standard_ineligible_comparison_correct": sum(left[standard_field] is None and right["strict"] == right["oracle"]
                                                         for left, right in selected),
            "mean_comparison_minus_standard_regret_both_eligible": (mean(observed_regret_interpretation) / 20000
                                                                     if observed_regret_interpretation else None),
        }

    return {"standard_raw_sha256": standard["raw_sha256"], "comparison_raw_sha256": comparison["raw_sha256"],
            "overall": compare(pairs),
            **{name: compare([(left, right) for left, right in pairs if left["stratum"] == name])
               for name in ("notice", "tariff")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true", help="Print current counts without writing scores")
    parser.add_argument("--input", nargs="+", help="Raw capture filenames in this directory")
    args = parser.parse_args()
    paths = [HERE / name for name in args.input] if args.input else sorted(HERE.glob("raw_*.jsonl"))
    results = {}
    for path in paths:
        panel, mode = path.stem.removeprefix("raw_").split("_", 1)
        result = evaluate(panel, mode, path, args.partial)
        results[(panel, mode)] = result
        if not args.partial:
            write_json(HERE / path.name.replace("raw_", "scores_").replace(".jsonl", ".json"), result)
        print(path.name, result["responses"], result["raw_json_objects"], result["format_statuses"])
        for field in ("strict", "format_sensitivity"):
            print(field, result["breakdowns"][field]["overall"])
    generic, schema = results.get(("main", "json_object")), results.get(("main", "action_schema"))
    if not args.partial and generic and schema:
        write_json(HERE / "comparison_main.json", compare_main(generic, "format_sensitivity", schema))
    reverse = results.get(("main", "action_schema_reverse"))
    if not args.partial and schema and reverse:
        write_json(HERE / "comparison_schema_order.json", compare_main(schema, "strict", reverse))


if __name__ == "__main__":
    main()
