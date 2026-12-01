"""Independently verify the local post hoc tariff intervention and paired actions."""

import argparse
from collections import Counter
from datetime import datetime
from fractions import Fraction
import json
from math import isclose
from pathlib import Path

from audit import (
    EARLY_ACTION, FOLLOWUP, amount, best_lookup, best_threshold, canonical, compute_corner,
    digest, read_json, read_jsonl, require, response_action, run_clock, smaller_rescue_cell,
    threshold_correct, tradeoff,
)


def coord(row):
    return row["contract"], row["arm"]


def fraction_record(value):
    return Fraction(value["numerator"], value["denominator"])


def timestamp(row, field):
    return datetime.fromisoformat(row[field])


def prompt_fields(body):
    messages = body["messages"]
    require([row["role"] for row in messages] == ["system", "user"], "Unexpected prompt roles")
    user = messages[1]["content"]
    require(isinstance(user, str), "Expected a serialized user snapshot")
    return json.loads(user), messages


def configured_rollout(body):
    return {field: value for field, value in body.items() if field != "messages"}


def check_existing_manifest(folder, request_file, manifest):
    require(digest(request_file.read_bytes()) == manifest["request_ledger_sha256"],
            f"Request ledger differs from manifest at {folder}")
    return read_jsonl(request_file)


def audit_inputs(probe, primary, original):
    old_manifest = read_json(original / "request_manifest.json")
    new_manifest = read_json(probe / "request_manifest.json")
    old_freeze = timestamp(old_manifest, "frozen_at_utc")
    new_freeze = timestamp(new_manifest, "frozen_at_utc")
    panel_dirs = {"fixed_price": primary, "fixed_price_local": original}
    for relative, expected in new_manifest["source_sha256"].items():
        prefix, suffix = relative.split("/", 1)
        require(digest((panel_dirs[prefix] / suffix).read_bytes()) == expected,
                f"Original audited source differs from intervention manifest at {relative}")
    for relative, expected in new_manifest["design_sha256"].items():
        require(digest((probe / relative).read_bytes()) == expected,
                f"Intervention source differs from its manifest at {relative}")
    require(digest((probe / "pairs.jsonl").read_bytes()) == new_manifest["pairs_sha256"],
            "Paired data differ from their freeze")
    original_complete = timestamp(read_json(original / "capture.json"), "completed_at_utc")
    require(old_freeze < original_complete <= new_freeze, "Intervention was not frozen after old observations")
    old_rows = check_existing_manifest(original, original / "requests.jsonl", old_manifest)
    new_rows = check_existing_manifest(probe, probe / "requests.jsonl", new_manifest)
    require(len(old_rows) == 32 and len(new_rows) == 16 and
            [row["ordinal"] for row in new_rows] == list(range(1, 17)),
            "Each new request needs a unique ordinal and the original capture must contain 32 prompts")
    old_requests = {coord(row): row for row in old_rows}
    new_requests = {coord(row): row for row in new_rows}
    original_corners = {
        (case["contract"], condition["arm"]): compute_corner(case["contract"], condition)
        for case in read_jsonl(primary / "cases.jsonl")
        for condition in case["conditions"] if condition["layout"] == 0
    }
    pair_rows = read_jsonl(probe / "pairs.jsonl")
    require(len(pair_rows) == len(new_requests) == len(original_corners) == 16 and
            {coord(row) for row in pair_rows} == new_requests.keys() == original_corners.keys(),
            "Pairing must use exactly every original layout-0 condition once")
    model_settings = ("model", "seed", "temperature", "max_tokens", "response_format", "runtime_arguments",
                      "weights_sha256", "server_executable_sha256", "llama_cpp_version")
    require(all(new_manifest[key] == old_manifest[key] for key in model_settings),
            "Intervention changes original model settings")
    seen = set()
    checked = []
    for row in pair_rows:
        key = coord(row)
        source = original_corners[key]
        require(row["level"] == source.level and row["layout"] == 0, f"Pair level or layout differs at {key}")
        original_snapshot, changed_snapshot = check_pair_requests(row, old_requests[key], new_requests[key])
        require(original_snapshot == source.snapshot, f"Old request differs from the frozen bank at {key}")
        change = {key for key in original_snapshot.keys() | changed_snapshot.keys()
                  if original_snapshot.get(key) != changed_snapshot.get(key)}
        require(change == {"packet_price"}, f"Pair changes fields other than packet price at {key}")
        outcomes = tuple(run_clock(changed_snapshot, x) for x in changed_snapshot["forecast"]["rows"])
        require(outcomes == source.outcomes, f"Intervention affects clock branches at {key}")
        rescue_counts = sorted(outcome.count for outcome in outcomes if outcome.rescued and outcome.count > 0)
        require(rescue_counts == row["rescue_counts"] and sum(x.count for x in outcomes) == row["total_count"],
                f"Pair incorrectly records rescue counts at {key}")
        new_query_cost, new_commit_gain, swapped_delta = tradeoff(changed_snapshot, outcomes)
        new_oracle = "wait" if swapped_delta < 0 else EARLY_ACTION[changed_snapshot["seat"]]
        for who, snapshot, delta, oracle in (("original", original_snapshot, source.delta, source.action),
                                             ("changed", changed_snapshot, swapped_delta, new_oracle)):
            piece = row[who]
            require(piece["oracle"] == oracle and fraction_record(piece["delta"]) == delta and
                    piece["packet_price_mills"] == 1000 * amount(snapshot["packet_price"]),
                    f"Frozen {who} label, price, or utility disagrees at {key}")
        old_price = amount(original_snapshot["packet_price"])
        new_price = amount(changed_snapshot["packet_price"])
        ratio = Fraction(7, 10) if source.level == "low" else Fraction(13, 10)
        require(new_price == Fraction(round(old_price * ratio * 1000), 1000) and
                abs(swapped_delta) >= Fraction(1, 10) and swapped_delta * source.delta < 0,
                f"Tariff intervention fails the planned economic contrast at {key}")
        for who in ("original", "changed"):
            tag = row[who]["request_body_sha256"]
            require(tag not in seen, "Repeated body in old/new tariff pairs")
            seen.add(tag)
        checked.append({
            "contract": source.contract, "arm": source.arm, "level": source.level, "role": source.snapshot["seat"],
            "smaller_rescue_cell_probability": str(smaller_rescue_cell(source)),
            "original_price": float(old_price), "changed_price": float(new_price),
            "original_extra_message_cost": float(source.query_cost),
            "original_net_commit_gain": float(source.commit_gain),
            "changed_extra_message_cost": float(new_query_cost),
            "changed_net_commit_gain": float(new_commit_gain),
            "original_delta": float(source.delta), "changed_delta": float(swapped_delta),
            "original_oracle": source.action, "changed_oracle": new_oracle,
        })
    require(min(amount(abs(row["changed_delta"])) for row in checked) ==
            fraction_record(new_manifest["minimum_changed_margin"]),
            "Minimum new margin differs from the manifest")
    return checked, (old_rows, old_manifest), (new_rows, new_manifest)


def check_pair_requests(pair, old_row, new_row):
    snapshots = []
    for stage, request in (("original", old_row), ("changed", new_row)):
        body = request["request"]
        snapshot, messages = prompt_fields(body)
        require(all(pair[stage][key] == request[key] for key in
                    ("ordinal", "request", "request_sha256", "request_body_sha256")) and
                digest(canonical(body)) == request["request_body_sha256"] and
                digest(canonical(messages)) == request["request_sha256"],
                f"Frozen {stage} hashes disagree at {coord(request)}")
        snapshots.append(snapshot)
    require(configured_rollout(old_row["request"]) == configured_rollout(new_row["request"]) and
            old_row["request"]["messages"][0] == new_row["request"]["messages"][0],
            f"Intervention changes model settings or instructions at {coord(new_row)}")
    return snapshots


def audit_capture(folder, request_rows, manifest):
    response_file = folder / "raw_responses.jsonl"
    if not response_file.is_file():
        return None
    attempts_file = folder / "attempts.jsonl"
    claims = read_jsonl(attempts_file)
    records = read_jsonl(response_file)
    require(len(records) <= len(claims) <= len(request_rows), "Capture ledger count exceeds request ledger")
    manifest_time = timestamp(manifest, "frozen_at_utc")
    identity = ("ordinal", "contract", "arm", "request_sha256", "request_body_sha256")
    out = {}
    for request, claim, record in zip(request_rows, claims, records):
        key = coord(request)
        require(all(request[field] == claim[field] == record[field] for field in identity),
                f"Capture order or request identities differ at {key}")
        require(manifest_time <= timestamp(claim, "started_at_utc") == timestamp(record, "started_at_utc"),
                f"Capture timing is inconsistent at {key}")
        snapshot, _ = prompt_fields(request["request"])
        response = record["response"]
        if isinstance(response, dict):
            require(json.loads(record["response_body_utf8"]) == response and
                    response["model"] == manifest["model"] and
                    response.get("system_fingerprint") == "b12864-2924a0e26",
                    f"Unexpected captured response or model at {key}")
        out[key] = response_action(response, record["http_status"], snapshot["legal_actions"])
    capture = read_json(folder / "capture.json")
    require(digest((folder / "request_manifest.json").read_bytes()) == capture["manifest_sha256"],
            "Capture points to a different request freeze")
    if capture.get("completed_at_utc"):
        require(len(records) == len(claims) == len(request_rows) and
                capture["attempts_sha256"] == digest(attempts_file.read_bytes()) and
                capture["raw_sha256"] == digest(response_file.read_bytes()),
                "Completed capture does not match its archived ledgers")
    return out


def price_shortcuts(pairs):
    report = {}
    for label, stages in (("changed_only", ["changed"]), ("old_and_changed", ["original", "changed"])):
        data = [(pair["contract"], amount(pair[f"{stage}_price"]), int(pair[f"{stage}_oracle"] != "wait"))
                for pair in pairs for stage in stages]
        fitted = best_threshold(data)
        held_out = 0
        for contract in sorted({c for c, _, _ in data}):
            train = [row for row in data if row[0] != contract]
            test = [row for row in data if row[0] == contract]
            held_out += threshold_correct(test, best_threshold(train))
        report[label] = {
            "conditions": len(data), "apparent_exact_price_lookup_correct": best_lookup(data),
            "price_threshold_correct": threshold_correct(data, fitted),
            "leave_one_contract_out_threshold_correct": held_out,
            "fitted_price": str(fitted[0]), "buy_if": ">=" if fitted[1] else "<",
        }
    return report


def compare_outcomes(pairs, old, new):
    counts = Counter()
    by_level = {level: Counter() for level in ("low", "high")}
    complete_by_contract = Counter()
    losses = {"original": [], "changed": []}
    pair_patterns = Counter()
    for item in pairs:
        key = coord(item)
        first = old.get(key, (None, "no_record"))
        second = new.get(key, (None, "no_record"))
        as_old, as_new = first[0], second[0]
        item.update(original_action=as_old, changed_action=as_new,
                    original_response_status=first[1], changed_response_status=second[1])
        result = Counter({"assigned_pairs": 1})
        for stage, action in (("original", as_old), ("changed", as_new)):
            if action is not None:
                result[f"{stage}_scorable"] += 1
                correct = action == item[f"{stage}_oracle"]
                result[f"{stage}_correct"] += correct
                losses[stage].append(0 if correct else abs(item[f"{stage}_delta"]))
        if as_old is not None and as_new is not None:
            result["complete_pairs"] += 1
            result["changed_choice"] += as_old != as_new
            correct_pair = as_old == item["original_oracle"] and as_new == item["changed_oracle"]
            result["correctly_directed_price_flip"] += correct_pair
            result["reverse_price_flip"] += as_old == item["changed_oracle"] and as_new == item["original_oracle"]
            result["retained_choice"] += as_old == as_new
            complete_by_contract[item["contract"]] += correct_pair
            pair_patterns[("W" if as_old == "wait" else "E") + ("W" if as_new == "wait" else "E")] += 1
        counts.update(result)
        by_level[item["level"]].update(result)
    return {
        "counts": dict(counts), "by_level": {key: dict(value) for key, value in by_level.items()},
        "both_price_pairs_correct_contracts": sum(count == 2 for count in complete_by_contract.values()),
        "paired_action_patterns_old_then_new": dict(pair_patterns),
        "mean_regret_scorable": {key: sum(values) / len(values) if values else None
                                for key, values in losses.items()},
    }


def verify_probe_results(folder, pairs, outcomes):
    summary_file, table_file = folder / "results.json", folder / "conditions.jsonl"
    if outcomes is None or not summary_file.is_file() or not table_file.is_file():
        return None
    report = read_json(summary_file)
    checks = 0
    for stage in ("original", "changed"):
        fields = {"scorable": outcomes["counts"][f"{stage}_scorable"],
                  "correct": outcomes["counts"][f"{stage}_correct"],
                  "mean_utility_loss_scorable": outcomes["mean_regret_scorable"][stage]}
        for key, expected in fields.items():
            require(isclose(report[stage][key], expected, abs_tol=1e-12, rel_tol=0),
                    f"Published intervention summary differs in {stage}/{key}")
            checks += 1
    for level, observed in (("all", outcomes["counts"]), *outcomes["by_level"].items()):
        group = report["price_flip_pairs"][level]
        for actual, expected in (("correct_direction", "correctly_directed_price_flip"),
                                 ("reverse_direction", "reverse_price_flip")):
            require(group[actual] == observed[expected], f"Published {level} flip count differs")
            checks += 1
        require(group.get("retained_early", 0) + group.get("retained_wait", 0) == observed["retained_choice"],
                f"Published {level} retention count differs")
        checks += 1
    require(report["all_four_correct_templates"] == outcomes["both_price_pairs_correct_contracts"],
            "Published intervention full-contract count differs")
    checks += 1
    indexed = {coord(pair): pair for pair in pairs}
    seen = set()
    for row in read_jsonl(table_file):
        key = coord(row)
        stage = row["period"]
        require((key, stage) not in seen and key in indexed and stage in ("original", "changed"),
                f"Unknown or repeated public intervention condition at {key}")
        seen.add((key, stage))
        pair = indexed[key]
        require(row["action"] == pair[f"{stage}_action"] and
                row["status"] == pair[f"{stage}_response_status"] and
                row["oracle"] == pair[f"{stage}_oracle"] and
                row["packet_price_mills"] == 1000 * amount(pair[f"{stage}_price"]) and
                isclose(float(fraction_record(row["delta"])), pair[f"{stage}_delta"], abs_tol=1e-12) and
                fraction_record(row["small_rescue_probability"]) == Fraction(pair["smaller_rescue_cell_probability"]),
                f"Published intervention actions or oracle differ at {stage}/{key}")
    require(len(seen) == 2 * len(pairs), "Published intervention table omits paired conditions")
    return {"condition_rows_checked": len(seen), "summary_fields_checked": checks,
            "conditions_sha256": digest(table_file.read_bytes()), "summary_sha256": digest(summary_file.read_bytes())}


def audit_probe(folder, primary, original):
    pairs, old_info, new_info = audit_inputs(folder, primary, original)
    old = audit_capture(original, *old_info)
    new = audit_capture(folder, *new_info)
    outcomes = compare_outcomes(pairs, old or {}, new or {}) if new is not None else None
    return {
        "registration": "A separate intervention after the original bank and its model responses were inspected.",
        "templates": 8, "pairs": len(pairs),
        "frozen_at_utc": new_info[1]["frozen_at_utc"],
        "manifest_sha256": digest((folder / "request_manifest.json").read_bytes()),
        "all_rescue_counts_and_branch_outcomes_equal_within_each_pair": True,
        "only_packet_price_changes_within_each_pair": True,
        "new_oracle_opposes_original_oracle_in_every_pair": True,
        "fixed_smaller_rescue_cell_rule": {"old_correct": 16, "changed_correct": 0},
        "price_only_shortcuts": price_shortcuts(pairs),
        "pair_details": pairs, "local_results": outcomes,
        "published_results_check": verify_probe_results(folder, pairs, outcomes),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, default=FOLLOWUP / "fixed_price_tariff_probe")
    parser.add_argument("--primary", type=Path, default=FOLLOWUP / "fixed_price")
    parser.add_argument("--original", type=Path, default=FOLLOWUP / "fixed_price_local")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = audit_probe(args.probe, args.primary, args.original)
    data = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(data)
    else:
        print(data.decode(), end="")


if __name__ == "__main__":
    main()
