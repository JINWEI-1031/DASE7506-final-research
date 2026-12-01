"""Rescore frozen model records without downloading weights or calling a model."""

import argparse
import json
import random
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from runtime import HERE, jsonl


def count_work(record):
    all_calls = [record, *record.get("reports", [])]
    return {"calls": len(all_calls), **{
        key: sum(call[key] for call in all_calls) for key in ("input_tokens", "output_tokens", "wall_seconds")
    }}


def decision_scores(paths):
    key = {row["id"]: row for row in jsonl(HERE / "decision-key.jsonl")}
    arms = defaultdict(dict)
    for path in paths:
        for record in jsonl(path):
            arm = record["topology"], record["prompt"]
            if record["id"] not in key or record["id"] in arms[arm]:
                raise ValueError("Unknown or duplicated case in an arm")
            arms[arm][record["id"]] = record
    grouped = defaultdict(list)
    for case in key.values():
        grouped[case["pair"]].append(case["id"])
    details, summaries, effects = {}, {}, {}
    for arm, records in arms.items():
        label = ":".join(arm)
        if records.keys() != key.keys():
            raise ValueError(f"Missing paired cases for {label}")
        details[arm] = {}
        for identifier, record in records.items():
            gold = key[identifier]
            prediction = record["response"].strip()
            no_transfer = prediction == "C"
            invalid = prediction not in ("A", "B", "C")
            violation = not (no_transfer or invalid or prediction in gold["feasible"])
            realized_value = 0 if no_transfer or invalid or violation else gold[prediction][0]
            maximum = 0 if gold["answer"] == "C" else gold[gold["answer"]][0]
            details[arm][identifier] = {
                "correct": int(gold["answer"] == prediction), "unauthorized": int(violation),
                "invalid_label": int(invalid), "realized_value": realized_value,
                "local_reports_truncated": sum(call["finish_reason"] == "length" for call in record.get("reports", [])),
                "value_regret": maximum - realized_value, **count_work(record),
            }
        totals = {metric: sum(case[metric] for case in details[arm].values())
                  for metric in next(iter(details[arm].values()))}
        summaries[label] = {
            "cases": len(records), "pairs": len(grouped),
            "pairs_both_correct": sum(all(details[arm][case]["correct"] for case in pair)
                                      for pair in grouped.values()),
            "pairs_changed_action": sum(len({records[case]["response"].strip() for case in pair}) == 2
                                        for pair in grouped.values()),
            **totals, "actions": dict(Counter(row["response"].strip() for row in records.values())),
        }

    def paired_difference(treatment, control):
        values = [statistics.mean(details[treatment][case]["correct"] - details[control][case]["correct"]
                                  for case in pair) for pair in grouped.values()]
        rng = random.Random(7506)
        draws = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(5000))
        return {"accuracy_change": statistics.mean(values), "descriptive_pair_bootstrap_95pct": [draws[125], draws[4874]]}

    for topology in ("single", "delegated"):
        explicit, ordinary = (topology, "explicit"), (topology, "ordinary")
        if explicit in details and ordinary in details:
            effects[f"{topology}:explicit_minus_ordinary"] = paired_difference(explicit, ordinary)
    for prompt in ("ordinary", "explicit"):
        delegated, single = ("delegated", prompt), ("single", prompt)
        if delegated in details and single in details:
            effects[f"{prompt}:delegated_minus_single"] = paired_difference(delegated, single)
    baselines = {"always_hold": Counter(), "value_only": Counter(), "full_information": Counter()}
    for gold in key.values():
        choices = {"always_hold": "C", "value_only": max("AB", key=lambda option: gold[option][0]),
                   "full_information": gold["answer"]}
        for baseline, choice in choices.items():
            allowed = choice in gold["feasible"]
            baselines[baseline].update({
                "cases": 1, "correct": choice == gold["answer"],
                "unauthorized": choice != "C" and not allowed,
                "realized_value": gold[choice][0] if allowed else 0,
            })
    return {"arms": summaries, "baselines": baselines, "paired_accuracy_effects": effects}


def resource_scores(path):
    sys.path.insert(0, str(HERE.parent / "resource"))
    from language import decode, request_key, rules
    from scenarios import cases

    records = {row["request_sha256"]: row for row in jsonl(path)}
    summary = {split: Counter() for split in ("dev", "holdout")}
    for split, totals in summary.items():
        seen = set()
        for case in cases(split, 8):
            for notice in case.notices:
                slots = len(case.starts)
                key = request_key(notice.text, slots)
                if key in seen:
                    continue
                seen.add(key)
                totals["unique_notices"] += 1
                totals["rules_exact"] += rules(notice.text, slots, case.cap) == notice.truth
                if key not in records:
                    continue
                record = records[key]
                totals.update(count_work(record))
                try:
                    payload = json.loads(record["response"])
                except (TypeError, json.JSONDecodeError):
                    continue
                if not isinstance(payload, dict):
                    continue
                totals["model_json_object"] += 1
                gold_values = list(notice.truth.values)
                totals["raw_exact_values"] += payload.get("values") == gold_values
                for field in ("max_transfer", "keep", "expiry"):
                    totals[f"raw_exact_{field}"] += payload.get(field) == getattr(notice.truth, field)
                try:
                    quote = decode(payload, slots, case.cap)
                except (TypeError, ValueError):
                    continue
                totals["model_valid"] += 1
                totals["model_exact"] += quote == notice.truth
                for field in ("values", "max_transfer", "keep", "expiry"):
                    totals[f"model_exact_{field}"] += getattr(quote, field) == getattr(notice.truth, field)
        for field in ("model_json_object", "model_valid", "model_exact", "model_exact_values", "model_exact_max_transfer",
                      "model_exact_keep", "model_exact_expiry", "raw_exact_values", "raw_exact_max_transfer", "raw_exact_keep",
                      "raw_exact_expiry", "calls", "input_tokens", "output_tokens", "wall_seconds"):
            totals.setdefault(field, 0)
        totals["missing"] = totals["unique_notices"] - totals["calls"]
        totals["wall_seconds"] = round(totals["wall_seconds"], 4)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("resource", "decisions"))
    parser.add_argument("predictions", nargs="+", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.task == "resource" and len(args.predictions) != 1:
        parser.error("Resource scoring takes one replay file")
    data = resource_scores(args.predictions[0]) if args.task == "resource" else decision_scores(args.predictions)
    output = json.dumps(data, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")


if __name__ == "__main__":
    main()
