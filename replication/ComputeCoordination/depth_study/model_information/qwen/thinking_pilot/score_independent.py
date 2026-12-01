"""Pair thinking on/off within the frozen pilot. Revalue incomplete answers over both legal actions."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import mean, median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from independent_check import (MODELS, STUDY, TOKEN_KEYS, best, bounds, checked_lines,
                               digest, encode, get, net)

BOOTSTRAP_DRAWS = 4000
BOOTSTRAP_SEED = 75062662
MODES = {False: "off", True: "on"}
CAP = 2048


def source_tables():
    database = {}
    for panel, parent in (("information", STUDY), ("cost_transfer", STUDY / "cost_transfer")):
        lock = get(parent / "lock.json")
        cases = checked_lines(parent, "cases.jsonl", lock)
        requests = checked_lines(parent, "requests.jsonl", lock)
        database[panel] = ({r["case"]: r for r in cases}, {r["case"]: r for r in requests})
    return database


def classify(receipt, legal):
    status = receipt["status"]
    finish = receipt.get("finish_reason")
    if finish == "length":
        return "truncated", None
    if status == "error":
        return "transport_or_provider_error", None
    if status != "valid":
        return ("malformed_or_illegal_action" if finish == "stop" else "other_finish"), None
    answer = json.loads(receipt["content"])
    assert finish == "stop" and answer == {"action": receipt["action"]}
    assert receipt["action"] in legal
    return "valid", receipt["action"]


def score(freeze, raw_dir):
    source = source_tables()
    manifest = get(freeze)
    opts = manifest["request_options"]
    expected_options = {"model": MODELS["qwen"], "temperature": .6, "top_p": .95,
                        "max_completion_tokens": CAP, "response_format": {"type": "text"},
                        "stream": True, "stream_options": {"include_usage": True}}
    assert opts == expected_options
    requests = manifest["requests"]
    groups = defaultdict(dict)
    expected_files = set()
    response_ids = set()
    for request in requests:
        panel, label, ident, source_hash, request_hash, thinking = (
            request[key] for key in ("panel", "template", "case", "source_request_hash", "request_hash", "thinking"))
        assert type(thinking) is bool
        mode = MODES[thinking]
        cases, originals = source[panel]
        context = cases[label]
        original = originals[ident]
        assert ident.startswith(label + "-") and source_hash == original["request_hash"] == digest(original["body"])
        transformed = dict(original["body"], **opts, enable_thinking=thinking)
        assert transformed.pop("thinking") == {"type": "disabled"}
        assert transformed.pop("max_tokens") == 96
        assert digest(transformed) == request_hash
        path = raw_dir / f"{request_hash}.json"
        assert path not in expected_files
        expected_files.add(path)
        receipt = get(path)
        assert all(receipt[key] == request[key] for key in
                   ("panel", "template", "case", "source_request_hash", "request_hash", "thinking"))
        assert receipt["requested_model"] == MODELS["qwen"] and receipt["endpoint"] == manifest["endpoint"]
        assert "reasoning_content" not in receipt
        if receipt["status"] == "valid":
            assert receipt["returned_model"] == MODELS["qwen"] and receipt["id"]
        if receipt.get("id"):
            assert receipt["id"] not in response_ids
            response_ids.add(receipt["id"])
        snapshot = json.loads(original["body"]["messages"][1]["content"])
        legal = snapshot["legal_actions"]
        status, selected = classify(receipt, legal)
        if panel == "information":
            world = ident[len(label) + 1:]
            assert world in ("joint_a", "joint_b")
            scores = net(context, context["probability_counts"][world], .35)
            assignment = world
        else:
            price = snapshot["packet_price"]
            assert price in (.1, .55, 1.4)
            scores = net(context, context["counts"], price)
            assignment = str(price)
        truth = best(scores)
        payoff = [scores[a] for a in legal] if selected is None else [scores[selected]]
        usage = receipt.get("usage") or {}
        usage_ok = all(type(usage.get(k)) is int and usage[k] >= 0 for k in TOKEN_KEYS)
        if usage_ok:
            assert usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
        guard = groups[panel, label].setdefault(mode, {})
        assert assignment not in guard
        guard[assignment] = {
            "case": ident, "status": status, "finish_reason": receipt.get("finish_reason"),
            "action": selected, "optimal_action": truth, "certain_correct": selected == truth,
            "possible_correct": selected is None or selected == truth,
            "net_lower": min(payoff), "net_upper": max(payoff), "oracle_net": scores[truth],
            "elapsed_ms": receipt.get("elapsed_ms"), "attempts": receipt.get("attempts"),
            "usage": {k: usage[k] for k in TOKEN_KEYS} if usage_ok else None,
            "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", usage.get("reasoning_tokens")),
        }
    assert expected_files == set(raw_dir.glob("*.json"))
    assert len(requests) == 112 and len(groups) == 24
    frozen_templates = {(r["panel"], r["template"], r["seat"], r["profile"]) for r in manifest["templates"]}
    assert frozen_templates == {(p, k, source[p][0][k]["seat"], source[p][0][k]["profile"]) for p, k in groups}

    rows = defaultdict(list)
    for (panel, label), modes in sorted(groups.items()):
        assignments = {"joint_a", "joint_b"} if panel == "information" else {"0.1", "0.55", "1.4"}
        assert set(modes) == {"off", "on"}
        assert all(set(outcomes) == assignments for outcomes in modes.values())
        case = source[panel][0][label]
        row = {"template": label, "seat": case["seat"], "profile": case["profile"], "outcomes": modes}
        for mode, answers in modes.items():
            row[mode] = {"complete": all(a["status"] == "valid" for a in answers.values()),
                         "exact_certain": all(a["certain_correct"] for a in answers.values()),
                         "exact_possible": all(a["possible_correct"] for a in answers.values()),
                         "net_lower": mean(a["net_lower"] for a in answers.values()),
                         "net_upper": mean(a["net_upper"] for a in answers.values()),
                         "oracle_net": mean(a["oracle_net"] for a in answers.values())}
        rows[panel].append(row)
    assert len(rows["information"]) == 16 and len(rows["cost_transfer"]) == 8
    assert sum(r["profile"] == "switch" for r in rows["information"]) == 12
    assert sum(r["profile"] in ("low_cross", "high_cross") for r in rows["cost_transfer"]) == 4
    return rows


def usage_summary(answers):
    elapsed = sorted(a["elapsed_ms"] for a in answers if isinstance(a["elapsed_ms"], (int, float)))
    usages = [a["usage"] for a in answers if a["usage"] is not None]
    reasoning = [a["reasoning_tokens"] for a in answers if isinstance(a["reasoning_tokens"], int)]
    return {"statuses": Counter(a["status"] for a in answers),
            "finish_reasons": Counter(str(a["finish_reason"]) for a in answers),
            "total_attempts": sum(a["attempts"] or 0 for a in answers),
            "usage_record_count": len(usages),
            "usage_total": {k: sum(u[k] for u in usages) for k in TOKEN_KEYS},
            "reasoning_token_record_count": len(reasoning), "reasoning_token_total": sum(reasoning),
            "latency_records": len(elapsed), "latency_median_ms": median(elapsed) if elapsed else None,
            "latency_max_ms": max(elapsed) if elapsed else None}


def resamples(rows):
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[row["seat"], row["profile"]].append(i)
    rng = Random(BOOTSTRAP_SEED)
    if all(len(group) == 1 for group in groups.values()):
        return ([tuple(rng.choices(range(len(rows)), k=len(rows))) for _ in range(BOOTSTRAP_DRAWS)],
                "descriptive whole-template bootstrap because each seat/profile cell is a singleton")
    return ([tuple(rng.choice(group) for group in groups.values() for _ in group)
             for _ in range(BOOTSTRAP_DRAWS)], "whole templates paired within seat/profile")


def difference_bands(lower, upper, draws):
    low = bounds(lower, draws)
    high = bounds(upper, draws)
    return {"legal_action_identified_range": [low["estimate"], high["estimate"]],
            "paired_bootstrap_for_lower_endpoint": low["ci95"],
            "paired_bootstrap_for_upper_endpoint": high["ci95"]}


def summarize(rows):
    draws, sampling = resamples(rows)
    n = len(rows)
    out = {"templates": n, "bootstrap_sampling": sampling, "modes": {}}
    for mode in MODES.values():
        stats = [r[mode] for r in rows]
        answers = [a for r in rows for a in r["outcomes"][mode].values()]
        lows = mean(s["net_lower"] for s in stats)
        highs = mean(s["net_upper"] for s in stats)
        oracle = mean(s["oracle_net"] for s in stats)
        out["modes"][mode] = {"complete_templates": sum(s["complete"] for s in stats),
                             "exact_template_count_range": [sum(s["exact_certain"] for s in stats),
                                                            sum(s["exact_possible"] for s in stats)],
                             "exact_prompt_count_range": [sum(a["certain_correct"] for a in answers),
                                                          sum(a["possible_correct"] for a in answers)],
                             "net_range": [lows, highs], "regret_range": [oracle - highs, oracle - lows],
                             "usage_latency": usage_summary(answers)}
    out["paired_exact_rate_conservative"] = bounds(
        [int(r["on"]["exact_certain"]) - int(r["off"]["exact_certain"]) for r in rows], draws)
    out["paired_exact_rate_range"] = difference_bands(
        [int(r["on"]["exact_certain"]) - int(r["off"]["exact_possible"]) for r in rows],
        [int(r["on"]["exact_possible"]) - int(r["off"]["exact_certain"]) for r in rows], draws)
    out["paired_net_on_minus_off"] = difference_bands(
        [r["on"]["net_lower"] - r["off"]["net_upper"] for r in rows],
        [r["on"]["net_upper"] - r["off"]["net_lower"] for r in rows], draws)
    complete = [r for r in rows if r["on"]["complete"] and r["off"]["complete"]]
    out["both_modes_complete_descriptive"] = {"n": len(complete),
        "net_delta": mean(r["on"]["net_lower"] - r["off"]["net_lower"] for r in complete) if complete else None}
    latencies = []
    for r in rows:
        for key, first in r["outcomes"]["off"].items():
            a = first["elapsed_ms"]
            b = r["outcomes"]["on"][key]["elapsed_ms"]
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                latencies.append(b - a)
    out["paired_latency_descriptive"] = {"n": len(latencies),
                                        "median_on_minus_off_ms": median(latencies) if latencies else None}
    assignment_summaries = {}
    for key in rows[0]["outcomes"]["off"]:
        assignment_summaries[key] = {mode: [sum(r["outcomes"][mode][key]["certain_correct"] for r in rows),
                                           sum(r["outcomes"][mode][key]["possible_correct"] for r in rows)]
                                     for mode in MODES.values()}
    out["assignment_exact_counts"] = assignment_summaries
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path, default=HERE / "freeze.json")
    parser.add_argument("--raw", type=Path, default=HERE / "raw")
    parser.add_argument("--output", type=Path, default=HERE / "independent_results")
    args = parser.parse_args()
    outputs = score(args.freeze, args.raw)
    result = {"freeze_sha256": sha256(args.freeze.read_bytes()).hexdigest(), "bootstrap_seed": BOOTSTRAP_SEED,
              "bootstrap_draws": BOOTSTRAP_DRAWS, "comparison": "thinking_on_minus_thinking_off",
              "number_of_requests": sum(len(r["outcomes"]["off"]) * 2 for rows in outputs.values() for r in rows)}
    args.output.mkdir(parents=True, exist_ok=True)
    for panel, panel_rows in outputs.items():
        profiles = ("switch",) if panel == "information" else ("low_cross", "high_cross")
        result[panel] = {"all": summarize(panel_rows),
                         "must_switch": summarize([r for r in panel_rows if r["profile"] in profiles]),
                         "dominance": summarize([r for r in panel_rows if r["profile"] not in profiles]),
                         "by_profile": {p: summarize([r for r in panel_rows if r["profile"] == p])
                                        for p in dict.fromkeys(r["profile"] for r in panel_rows)}}
        (args.output / f"{panel}_paired.jsonl").write_bytes(b"".join(encode(row) + b"\n" for row in panel_rows))
    (args.output / "summary.json").write_bytes((json.dumps(result, indent=2, sort_keys=True) + "\n").encode())
    print("Scored 112 paired-condition responses covering 24 templates.")


if __name__ == "__main__":
    main()
