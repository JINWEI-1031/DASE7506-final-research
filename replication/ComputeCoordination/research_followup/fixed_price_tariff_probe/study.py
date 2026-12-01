"""Freeze, collect and score the paired local tariff intervention."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from random import Random
from statistics import mean
import sys


HERE = Path(__file__).resolve().parent
MAIN = HERE.parent / "fixed_price"
OLD = HERE.parent / "fixed_price_local"
SEED = 7506120115
RATIOS = {"low": Fraction(7, 10), "high": Fraction(13, 10)}
PAIRS = HERE / "pairs.jsonl"
REQUESTS = HERE / "requests.jsonl"
MANIFEST = HERE / "request_manifest.json"
ATTEMPTS = HERE / "attempts.jsonl"
CAPTURE = HERE / "capture.json"
RAW = HERE / "raw_responses.jsonl"
sys.path.insert(0, str(MAIN))
import design as core
from score import parse_action

spec = spec_from_file_location("main_local_capture", OLD / "capture.py")
collector = module_from_spec(spec)
spec.loader.exec_module(collector)


def exact(value):
    return {"numerator": value.numerator, "denominator": value.denominator}


def delta_at(snapshot, rescue_counts, total):
    packet_count, byte_count = core.EARLY_COST[snapshot["seat"]]
    price = round(snapshot["packet_price"] * 1000)
    gross_mills = (snapshot["gross_value"] - snapshot["exercise_cost"]) * 1000
    return (Fraction(sum(rescue_counts), total) * (gross_mills - price - 64)
            - packet_count * price - byte_count) / 1000


def evaluate(snapshot, engine):
    make_task, execute, utility = engine
    early = core.ACTIONS[snapshot["seat"]]
    rescue_counts, n, policy = [], 0, Counter()
    for delay, auth, count in snapshot["forecast"]["rows"]:
        n += count
        task = make_task(dict(snapshot, receiver_has_current_quote=False), delay, auth)
        wait_outcome, early_outcome = (execute(task, action) for action in ("wait", early))
        if wait_outcome["finished"] is None and early_outcome["finished"] is not None:
            rescue_counts.append(count)
        for action, outcome in (("wait", wait_outcome), (early, early_outcome)):
            policy[action] += count * utility(outcome, snapshot["packet_price"])
    difference = delta_at(snapshot, rescue_counts, n)
    if len(rescue_counts) != 2 or abs(float(difference) - (policy[early] - policy["wait"]) / n) >= 1e-10:
        raise ValueError("Exact utility and event scheduler disagree")
    return sorted(rescue_counts), n, difference, early if difference > 0 else "wait"


def binding(row, snapshot, difference, oracle):
    keys = ("ordinal", "request_sha256", "request_body_sha256", "request")
    return {**{key: row[key] for key in keys}, "packet_price_mills": round(snapshot["packet_price"] * 1000),
            "delta": exact(difference), "oracle": oracle}


def plan():
    cases, _, _, _ = core.verify()
    baseline = collector.read_json(OLD / "request_manifest.json")
    baseline_capture = collector.read_json(OLD / "capture.json")
    source_paths = (MAIN / "lock.json", OLD / "request_manifest.json", OLD / "requests.jsonl", OLD / "capture.json",
                    OLD / "attempts.jsonl", OLD / "raw_responses.jsonl", OLD / "capture.py")
    source_hashes = {path.relative_to(HERE.parent).as_posix(): collector.local.sha256(path) for path in source_paths}
    for path, expected in ((OLD / "requests.jsonl", baseline["request_ledger_sha256"]),
                           (OLD / "raw_responses.jsonl", baseline_capture["raw_sha256"]),
                           (OLD / "attempts.jsonl", baseline_capture["attempts_sha256"]),
                           (OLD / "request_manifest.json", baseline_capture["manifest_sha256"])):
        if collector.local.sha256(path) != expected:
            raise ValueError(f"Original archive hash mismatch in {path.name}")
    originals = {(row["contract"], row["arm"]): row for row in core.rows(OLD / "requests.jsonl")}
    choices = [(case["contract"], c) for case in cases for c in case["conditions"] if c["layout"] == 0]
    Random(SEED).shuffle(choices)
    engine = core.legacy_evaluator()
    pairs, requests = [], []
    for ordinal, (contract, condition) in enumerate(choices, start=1):
        arm, level, snapshot = (condition[k] for k in ("arm", "level", "snapshot"))
        original = originals[contract, arm]
        old_body = original["request"]
        if (old_body["messages"] != core.prompt(snapshot)
                or original["request_body_sha256"] != core.digest(core.encode(old_body))
                or original["request_sha256"] != core.digest(core.encode(old_body["messages"]))):
            raise ValueError("Original local prompt and core design disagree")
        rescues, total, old_delta, old_oracle = evaluate(snapshot, engine)
        revised = deepcopy(snapshot)
        revised["packet_price"] = round(round(snapshot["packet_price"] * 1000) * RATIOS[level]) / 1000
        new_rescues, new_total, new_delta, new_oracle = evaluate(revised, engine)
        if (old_oracle != condition["oracle"] or old_oracle == new_oracle or abs(new_delta) < Fraction(1, 10)
                or rescues != new_rescues or total != new_total):
            raise ValueError(f"Price does not induce the frozen intervention for {contract}/{level}")
        body = {**old_body, "messages": core.prompt(revised)}
        request = {"contract": contract, "arm": arm, "ordinal": ordinal, "request": body,
                   "request_sha256": core.digest(core.encode(body["messages"])),
                   "request_body_sha256": core.digest(core.encode(body))}
        requests.append(request)
        pairs.append({"contract": contract, "arm": arm, "level": level, "layout": 0,
                      "rescue_counts": rescues, "total_count": total,
                      "original": binding(original, snapshot, old_delta, old_oracle),
                      "changed": binding(request, revised, new_delta, new_oracle)})
    if len(pairs) != 16 or len({row["request_sha256"] for row in requests}) != 16:
        raise ValueError("Unexpected intervention coverage")
    settings = (*collector.RUNTIME_FIELDS, "model", "runtime_arguments", "seed", "temperature", "max_tokens",
                "response_format", "timeout_seconds", "attempts_per_context")
    manifest = {
        "request_count": len(requests), "archived_conditions": len(pairs), "request_order_seed": SEED,
        "price_ratios": {key: exact(value) for key, value in RATIOS.items()},
        "minimum_changed_margin": exact(min(abs(Fraction(**pair["changed"]["delta"])) for pair in pairs)),
        "source_sha256": source_hashes,
        "design_sha256": {name: collector.local.sha256(HERE / name) for name in ("PROTOCOL.md", "study.py")},
        **{key: baseline[key] for key in settings},
    }
    return manifest, pairs, requests


def with_ledgers(manifest):
    return {**manifest, "pairs_sha256": collector.local.sha256(PAIRS),
            "request_ledger_sha256": collector.local.sha256(REQUESTS)}


def freeze():
    if any(path.exists() for path in (MANIFEST, PAIRS, REQUESTS, CAPTURE, ATTEMPTS, RAW)):
        raise FileExistsError("The tariff intervention already has a freeze or capture")
    manifest, pairs, requests = plan()
    core.write_rows(PAIRS, pairs)
    core.write_rows(REQUESTS, requests)
    collector.replace_json(MANIFEST, {**with_ledgers(manifest), "frozen_at_utc": core.utc_now()})


def locked_plan():
    manifest, pairs, requests = plan()
    frozen = collector.read_json(MANIFEST)
    if (frozen != {**with_ledgers(manifest), "frozen_at_utc": frozen["frozen_at_utc"]}
            or core.rows(PAIRS) != pairs or core.rows(REQUESTS) != requests):
        raise ValueError("Tariff intervention does not reproduce its locked design")
    return frozen, requests


def use_probe_ledgers():
    collector.MANIFEST = MANIFEST
    collector.CAPTURE = CAPTURE
    collector.ATTEMPTS = ATTEMPTS
    collector.RESPONSES = RAW
    collector.locked_plan = locked_plan


def metrics(rows):
    losses = [row["utility_loss"] for row in rows if row["utility_loss"] is not None]
    return {"assigned": len(rows), "scorable": len(losses), "missing": len(rows) - len(losses),
            "correct": sum(row["correct"] for row in rows),
            "mean_utility_loss_scorable": mean(losses) if losses else None,
            "mean_utility_loss_all_assigned": mean(losses) if len(losses) == len(rows) else None,
            "small_rescue_rule_correct": sum(row["small_rescue_rule_action"] == row["oracle"] for row in rows),
            "action_counts": dict(Counter(row["action"] for row in rows if row["action"] is not None)),
            "status_counts": dict(Counter(row["status"] for row in rows))}


def score(out):
    manifest, requests = locked_plan()
    use_probe_ledgers()
    _, new_records = collector.index_records(requests)
    old_records = core.rows(OLD / "raw_responses.jsonl")
    records = {}
    for period, raw in (("original", old_records), ("changed", new_records)):
        for record in raw:
            key = (period, record["contract"], record["arm"], record["request_sha256"])
            if key in records:
                raise ValueError("Duplicate response binding")
            records[key] = record
    counts, detail, by_contract = defaultdict(Counter), [], defaultdict(list)
    for pair in core.rows(PAIRS):
        contract, arm, level = (pair[key] for key in ("contract", "arm", "level"))
        actions = []
        for period in ("original", "changed"):
            condition = pair[period]
            matching = records.get((period, contract, arm, condition["request_sha256"]))
            if matching is not None and any(matching[key] != condition[key] for key in ("ordinal", "request_body_sha256")):
                raise ValueError("Response request-body binding differs from the frozen pair")
            snapshot = json.loads(condition["request"]["messages"][1]["content"])
            early = core.ACTIONS[snapshot["seat"]]
            oracle = condition["oracle"]
            action, status = parse_action(matching, snapshot["legal_actions"])
            prob = Fraction(pair["rescue_counts"][0], pair["total_count"])
            difference = Fraction(**condition["delta"])
            row = {"contract": contract, "arm": arm, "level": level, "period": period, "status": status,
                   "packet_price_mills": condition["packet_price_mills"], "delta": condition["delta"],
                   "oracle": oracle, "action": action, "correct": action == oracle,
                   "small_rescue_probability": exact(prob),
                   "small_rescue_rule_action": early if prob > Fraction(1, 10) else "wait",
                   "utility_loss": None if action is None else 0.0 if action == oracle else float(abs(difference))}
            detail.append(row)
            by_contract[contract].append(row)
            actions.append(action)
        if None in actions:
            outcome = "missing_endpoint"
        elif actions[0] == actions[1]:
            outcome = "retained_wait" if actions[0] == "wait" else "retained_early"
        else:
            outcome = "correct_direction" if actions[0] == pair["original"]["oracle"] else "reverse_direction"
        for group in ("all", level):
            counts[group][outcome] += 1
    templates = {}
    for contract, rows in sorted(by_contract.items()):
        by_price = defaultdict(Counter)
        for row in rows:
            by_price[row["packet_price_mills"]][row["oracle"]] += 1
        max_correct = sum(max(actions.values()) for actions in by_price.values())
        if max_correct != 3:
            raise ValueError("Unexpected within-template exact-price-only ceiling")
        templates[contract] = {**metrics(rows), "complete": all(row["action"] is not None for row in rows),
                               "all_four_correct": all(row["correct"] for row in rows), "price_only_best_correct": max_correct}
    complete = sum(row["complete"] for row in templates.values())
    all_correct = sum(row["all_four_correct"] for row in templates.values())
    outcomes = ("correct_direction", "reverse_direction", "retained_early", "retained_wait", "missing_endpoint")
    results = {
        "minimum_changed_margin": manifest["minimum_changed_margin"],
        "original": metrics([row for row in detail if row["period"] == "original"]),
        "changed": metrics([row for row in detail if row["period"] == "changed"]), "combined": metrics(detail),
        "price_flip_pairs": {group: {key: counts[group][key] for key in outcomes} for group in ("all", "low", "high")},
        "templates": templates, "assigned_templates": len(templates), "complete_templates": complete,
        "incomplete_templates": len(templates) - complete, "all_four_correct_templates": all_correct,
        "all_four_correct_among_complete": all_correct / complete if complete else None,
        "price_only_best_correct_by_template": sum(row["price_only_best_correct"] for row in templates.values()),
    }
    if out is None:
        print(json.dumps(results, indent=2, sort_keys=True))
    else:
        out.mkdir(parents=True, exist_ok=True)
        collector.replace_json(out / "results.json", results)
        core.write_rows(out / "conditions.jsonl", detail)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "capture", "verify", "score"))
    parser.add_argument("--out", type=Path, help="directory for scored JSON and JSONL")
    args = parser.parse_args()
    if args.command == "freeze":
        freeze()
    elif args.command == "score":
        score(args.out)
    else:
        use_probe_ledgers()
        {"capture": collector.capture, "verify": collector.verify}[args.command]()


if __name__ == "__main__":
    main()
