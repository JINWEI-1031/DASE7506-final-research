"""Score paired Qwen decision support, descriptor control, and exact readout offline."""

import argparse
from collections import Counter, defaultdict
import csv
from fractions import Fraction
import json
from pathlib import Path
import re
from statistics import mean

from run import HERE, BASELINE_DIR, MODES, baseline, capture_index, load_bank
from schema_run import schema_bank


class Pairs(list):
    """Preserve duplicates and distinguish JSON objects from arrays."""


def reject_constant(token):
    raise ValueError(f"Non-JSON constant: {token}")


def parse_action(record, legal):
    if record is None:
        return None, None, "missing", None, None
    response = record["response"]
    choice = response["choices"][0]
    usage = response.get("usage", {})
    tokens = (usage.get("prompt_tokens"), usage.get("completion_tokens"))
    message = choice["message"]
    if choice["finish_reason"] != "stop" or message.get("refusal"):
        return None, None, "incomplete_or_refusal", *tokens

    def object_pairs(text):
        try:
            parsed = json.loads(text, object_pairs_hook=Pairs, parse_constant=reject_constant)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, Pairs) else None

    content = message["content"]
    parsed = object_pairs(content)
    if parsed and len(parsed) == 1:
        key, action = parsed[0]
        if key == "action" and action in legal:
            return action, action, "valid", *tokens

    if isinstance(content, str):
        fenced = re.fullmatch(r"\s*```(?:json)?\s*(.*?)\s*```\s*", content, flags=re.DOTALL | re.IGNORECASE)
        if fenced:
            parsed = object_pairs(fenced[1])
    values = [value for key, value in parsed or [] if key == "action"]
    sensitivity = values[0] if len(values) == 1 and values[0] in legal else None
    return None, sensitivity, "invalid_action_object", *tokens


def readout(assisted_body, early):
    """Select using only the printed decision-support numbers and legal action."""
    suffix = assisted_body["messages"][1]["content"].splitlines()[-3:]
    stats = {key: Fraction(value) for key, value in (line.split(" = ") for line in suffix)}
    margin = stats["r"] * stats["Q"] - stats["C"]
    return early if margin > 0 else "wait", margin


def describe(rows, mode):
    by_contract = defaultdict(list)
    for row in rows:
        by_contract[row["contract"]].append(row)
    regret = [0 if row[mode] == row["oracle"] else abs(row["delta_20mills"]) / 20000
              for row in rows if row[mode] is not None]
    prompt = [row[f"{mode}_prompt_tokens"] for row in rows if row[f"{mode}_prompt_tokens"] is not None]
    completion = [row[f"{mode}_completion_tokens"] for row in rows
                  if row[f"{mode}_completion_tokens"] is not None]
    statuses = Counter(row[f"{mode}_status"] for row in rows)
    return {
        "assigned": len(rows), "valid": len(regret),
        "missing": statuses["missing"], "invalid": len(rows) - statuses["missing"] - len(regret),
        "correct": sum(row[mode] == row["oracle"] for row in rows),
        "wait": sum(row[mode] == "wait" for row in rows),
        "act_now": sum(row[mode] == row["early"] for row in rows),
        "complete_templates": sum(all(row[mode] is not None for row in group) for group in by_contract.values()),
        "fully_correct_templates": sum(all(row[mode] == row["oracle"] for row in group) for group in by_contract.values()),
        "mean_regret_valid": mean(regret) if regret else None,
        "mean_prompt_tokens": mean(prompt) if prompt else None,
        "mean_completion_tokens": mean(completion) if completion else None,
        "statuses": dict(statuses),
    }


def compare(rows, first, second):
    paired = [row for row in rows
              if row[f"{first}_status"] != "missing" and row[f"{second}_status"] != "missing"]
    valid = [row for row in paired if row[first] is not None and row[second] is not None]
    improved = sum(row[first] != row["oracle"] and row[second] == row["oracle"] for row in valid)
    worsened = sum(row[first] == row["oracle"] and row[second] != row["oracle"] for row in valid)
    first_regret = [0 if row[first] == row["oracle"] else abs(row["delta_20mills"]) / 20000 for row in valid]
    second_regret = [0 if row[second] == row["oracle"] else abs(row["delta_20mills"]) / 20000 for row in valid]
    return {
        "both_recorded": len(paired),
        "both_valid": len(valid),
        "invalid_to_valid": sum(row[first] is None and row[second] is not None for row in paired),
        "valid_to_invalid": sum(row[first] is not None and row[second] is None for row in paired),
        "both_invalid": sum(row[first] is None and row[second] is None for row in paired),
        "changed_action_when_both_valid": sum(row[first] != row[second] for row in valid),
        "unchanged_action_when_both_valid": sum(row[first] == row[second] for row in valid),
        "wrong_to_correct_when_both_valid": improved,
        "correct_to_wrong_when_both_valid": worsened,
        "both_correct": sum(row[first] == row["oracle"] and row[second] == row["oracle"] for row in valid),
        "both_wrong": sum(row[first] != row["oracle"] and row[second] != row["oracle"] for row in valid),
        "paired_correct_fraction_change": (improved - worsened) / len(valid) if valid else None,
        "first_mean_regret_both_valid": mean(first_regret) if valid else None,
        "second_mean_regret_both_valid": mean(second_regret) if valid else None,
    }


def score(results_dir, baseline_path, schema, partial, write_partial, checkpoint=False):
    bank, inputs = schema_bank() if schema else load_bank()
    paths = {"baseline": baseline_path, **{mode: results_dir / f"raw_{mode}.jsonl" for mode in MODES}}
    captures = {mode: {} if checkpoint and mode == "format_control" else capture_index(path, bank, mode)
                for mode, path in paths.items()}
    if checkpoint:
        if any(captures[mode].keys() != bank.keys() for mode in ("baseline", "assisted")):
            raise ValueError("Checkpoint needs completed baseline and assisted captures")
    modes = (*captures, "deterministic")
    complete = all(data.keys() == bank.keys() for data in captures.values())
    if not partial and not complete:
        missing = {mode: len(bank) - len(data) for mode, data in captures.items()}
        raise ValueError(f"Missing capture rows by condition: {missing}")

    rows = []
    for key, case in sorted(bank.items()):
        corner = case["corner"]
        oracle = corner["oracle"]
        decision, margin = readout(case["bodies"]["assisted"], case["early"])
        if decision != oracle or margin != case["gain"]:
            raise ValueError(f"Presented statistics disagree with archived oracle: {key}")
        row = {"contract": key[0], "arm": key[1], "stratum": case["stratum"],
               "legal_actions": "/".join(corner["snapshot"]["legal_actions"]),
               "oracle": oracle, "early": case["early"], "delta_20mills": corner["delta_20mills"],
               "deterministic": decision, "deterministic_status": "valid",
               "deterministic_prompt_tokens": None, "deterministic_completion_tokens": None}
        for mode, captured in captures.items():
            action, extracted, status, prompt, generation = parse_action(captured.get(key), corner["snapshot"]["legal_actions"])
            row.update({mode: action, f"{mode}_status": status, f"{mode}_prompt_tokens": prompt,
                        f"{mode}_completion_tokens": generation, f"{mode}_extract": extracted,
                        f"{mode}_extract_status": "valid" if extracted is not None else status,
                        f"{mode}_extract_prompt_tokens": prompt,
                        f"{mode}_extract_completion_tokens": generation})
        rows.append(row)

    strata = {"all": rows, **{name: [row for row in rows if row["stratum"] == name]
                              for name in sorted({row["stratum"] for row in rows})}}
    contrasts = [("baseline", "assisted"), ("baseline", "format_control"),
                 ("format_control", "assisted"), ("assisted", "deterministic")]
    sensitivity_modes = (*[f"{mode}_extract" for mode in captures], "deterministic")
    sensitivity_contrasts = [
        (f"{first}_extract", second if second == "deterministic" else f"{second}_extract")
        for first, second in contrasts
    ]
    summary = {
        "complete": complete, "grammar": "legal_action_schema" if schema else "json_object",
        "baseline_capture_filename": baseline_path.name,
        "input_sha256": {path.name: baseline.sha256(path) for path in inputs},
        "description": {mode: {name: describe(group, mode) for name, group in strata.items()} for mode in modes},
        "comparisons": {f"{first}_to_{second}": {name: compare(group, first, second)
                                               for name, group in strata.items()}
                        for first, second in contrasts},
        "action_extraction_sensitivity": {
            "description": {mode: {name: describe(group, mode) for name, group in strata.items()}
                            for mode in sensitivity_modes},
            "comparisons": {f"{first}_to_{second}": {name: compare(group, first, second)
                                                    for name, group in strata.items()}
                            for first, second in sensitivity_contrasts},
        },
    }
    if checkpoint:
        manifest = json.loads((results_dir / "capture_manifest.json").read_bytes())
        summary["raw_sha256"] = {mode: baseline.sha256(paths[mode]) for mode in ("baseline", "assisted")}
        if manifest["outputs"]["assisted"]["sha256"] != summary["raw_sha256"]["assisted"]:
            raise ValueError("Frozen assisted capture checksum changed")
        summary["checkpoint_note"] = "Direct and assisted captures complete. Format control pending in this checkpoint."
        baseline.write_json(results_dir / "direct_assisted_checkpoint.json", summary)
    if not partial or write_partial:
        manifest = json.loads((results_dir / "capture_manifest.json").read_bytes())
        summary["raw_sha256"] = {mode: baseline.sha256(path) for mode, path in paths.items() if path.exists()}
        for mode in MODES:
            expected = manifest["outputs"].get(mode)
            if expected and summary["raw_sha256"].get(mode) != expected["sha256"]:
                raise ValueError(f"Frozen {mode} capture checksum changed")
            if not partial and not expected:
                raise ValueError(f"Missing manifest output for {mode}")
        output = results_dir / "pairs.csv"
        with output.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        summary["pairs_sha256"] = baseline.sha256(output)
        baseline.write_json(results_dir / "summary.json", summary)
    for rubric in (summary, summary["action_extraction_sensitivity"]):
        print(json.dumps({mode: values["all"] for mode, values in rubric["description"].items()}, indent=2))
        print(json.dumps({name: values["all"] for name, values in rubric["comparisons"].items()}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--schema", action="store_true", help="Score strict legal-action schema captures")
    parser.add_argument("--partial", action="store_true", help="Inspect incomplete captures without writing results")
    parser.add_argument("--write-partial", action="store_true", help="Save a labeled checkpoint of incomplete captures")
    parser.add_argument("--checkpoint-direct-assisted", action="store_true",
                        help="Save completed direct and assisted statistics, excluding pending control")
    args = parser.parse_args()
    grammar = "action_schema" if args.schema else "json_object"
    source = args.baseline or BASELINE_DIR / f"raw_main_{grammar}.jsonl"
    results = args.output or HERE / ("schema_results" if args.schema else "results")
    score(results, source, args.schema, args.partial or args.write_partial or args.checkpoint_direct_assisted,
          args.write_partial, args.checkpoint_direct_assisted)


if __name__ == "__main__":
    main()
