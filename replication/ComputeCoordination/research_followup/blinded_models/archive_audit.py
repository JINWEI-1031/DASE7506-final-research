"""Audit archived provider responses on the two identical-label joint-table arms."""

from collections import Counter
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import json
from random import Random
from statistics import mean

from design import ROOT, STUDY, encode, write_rows

WORLDS = ("joint_a", "joint_b")
MODELS = ("deepseek", "qwen")
SEED = 7506120112
MODE = "calibrated paired forecast"


def imported(path, name):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def table_parts(request):
    body = deepcopy(request["body"])
    prompt = json.loads(body["messages"][1]["content"])
    forecast = prompt["forecast_table"]
    assert forecast["type"] == MODE
    rows = forecast["rows"]
    counts = [row.pop() for row in rows]
    body["messages"][1]["content"] = prompt
    return body, counts


def marginal_blind_cue(case, world):
    snapshot = case["snapshot"]
    early = next(action for action in snapshot["legal_actions"] if action != "wait")
    if snapshot["receiver_has_current_quote"]:
        return "wait"

    def timely(arrival, window):
        opening, deadline, notice = window
        return max(arrival, notice, opening) + snapshot["work_ticks"] <= min(deadline, snapshot["horizon"])

    if (all(timely(max(case["delays"]), window) for window in case["authorization"])
            and not any(timely(snapshot["fallback_arrival"], window) for window in case["authorization"])):
        return early
    return early if case["probability_counts"][world][0] > 4 else "wait"


def compact_row(case, audit, raw_actions, requests):
    label = case["case"]
    left, left_counts = table_parts(requests[label + "-joint_a"])
    right, right_counts = table_parts(requests[label + "-joint_b"])
    assert left == right and left_counts != right_counts
    scores = {world: audit.net(case, case["probability_counts"][world], .35) for world in WORLDS}
    oracle = [audit.best(scores[world]) for world in WORLDS]
    cue = [marginal_blind_cue(case, world) for world in WORLDS]
    early = next(action for action in case["snapshot"]["legal_actions"] if action != "wait")
    row = {"case": label, "profile": case["profile"], "seat": case["seat"], "oracle": oracle,
           "cue": cue, "utility_by_world_action": scores,
           "request_hashes": {world: requests[label + "-" + world]["request_hash"] for world in WORLDS}}
    for model in MODELS:
        actions = [raw_actions[model][label + "-" + world] for world in WORLDS]
        matched = mean(scores[world][action] for world, action in zip(WORLDS, actions))
        swapped = mean(scores[world][action] for world, action in zip(WORLDS, reversed(actions)))
        optimum = mean(scores[world][action] for world, action in zip(WORLDS, oracle))
        shape = {("wait", "wait"): "wait/wait", (early, early): "early/early",
                 (early, "wait"): "early/wait", ("wait", early): "wait/early"}
        row[model] = {"actions": actions, "shape": shape[tuple(actions)],
                      "matched": matched, "swapped": swapped, "gap": matched - swapped,
                      "regret": optimum - matched,
                      "correct": [action == ideal for action, ideal in zip(actions, oracle)]}
    return row


def intervals(values):
    rng = Random(SEED)
    draws = sorted(mean(rng.choices(values, k=len(values))) for _ in range(4000))
    return {"mean": mean(values), "percentile_95": [draws[99], draws[3899]]}


def summarize(rows):
    cue_correct = [sum(a == b for a, b in zip(row["cue"], row["oracle"])) for row in rows]
    summary = {"templates": len(rows), "eligible_joint_actions": len(rows) * 2,
               "cue_actions_correct": sum(cue_correct), "cue_both_correct": cue_correct.count(2)}
    for model in MODELS:
        responses = [row[model] for row in rows]
        summary[model] = {
            "literal_actions": {world: dict(Counter(item["actions"][index] for item in responses))
                                for index, world in enumerate(WORLDS)},
            "decision_patterns": dict(Counter(item["shape"] for item in responses)),
            "actions_correct": sum(sum(item["correct"]) for item in responses),
            "both_correct": sum(all(item["correct"]) for item in responses),
            "reverse_switch": sum(item["actions"] != row["oracle"] and item["actions"] == row["oracle"][::-1]
                                  for item, row in zip(responses, rows)),
            "both_agree_with_cue": sum(item["actions"] == row["cue"] for item, row in zip(responses, rows)),
            "mean_matched": mean(item["matched"] for item in responses),
            "mean_swapped": mean(item["swapped"] for item in responses),
            "matched_minus_swapped": intervals([item["gap"] for item in responses]),
            "regret": intervals([item["regret"] for item in responses]),
        }
    summary["qwen_minus_deepseek_alignment"] = intervals([row["qwen"]["gap"] - row["deepseek"]["gap"] for row in rows])
    return summary


def main():
    audit = imported(STUDY / "qwen" / "independent_check.py", "archive_independent")
    cases, actions, _, usage = audit.load("information", STUDY / "qwen" / "raw")
    folder = STUDY
    request_rows = audit.checked_lines(folder, "requests.jsonl", audit.get(folder / "lock.json"))
    requests = {row["case"]: row for row in request_rows}
    rows = [compact_row(case, audit, actions, requests) for case in cases]
    groups = {"all": rows, **{profile: [row for row in rows if row["profile"] == profile]
                              for profile in ("switch", "wait_control", "early_control")}}
    for seat in ("receiver", "owner"):
        groups["switch_" + seat] = [row for row in rows if row["profile"] == "switch" and row["seat"] == seat]
    result = {"same_label_table_only_verified_pairs": len(rows), "label": MODE,
              "historical_full_panel_raw_validation": usage,
              "method": "Within each template swap the two archived selected actions across joint worlds; percentile intervals resample whole templates.",
              "groups": {group: summarize(subset) for group, subset in groups.items()}}
    write_rows(ROOT / "archive_actions.jsonl", rows)
    (ROOT / "archive_results.json").write_bytes(json.dumps(result, indent=2, sort_keys=True).encode() + b"\n")
    print(encode(result["groups"]["switch"]).decode())


if __name__ == "__main__":
    main()
