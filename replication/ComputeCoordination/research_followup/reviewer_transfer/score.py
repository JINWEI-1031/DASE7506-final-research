"""Audit held-out policy effects against the discrete-event executor."""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
import json
from random import Random
from statistics import mean
import sys

from cohort_design import ACTIONS, KINDS, PACKETS, PROVIDERS, ROOT, verify
from collect_live import checked_records

sys.path.insert(0, str(ROOT.parents[1] / "deepseek_experiment"))
from simulator import PACKET_BYTES, Task, execute

BOOTSTRAP_SEED = 7506032210
BOOTSTRAP_DRAWS = 10000
BASELINES = (
    "earliest_notice", "best_single_rescue", "marginal_independence", "always_wait", "always_early",
    "unpriced_rescue", "early_success_only", "mechanism_ablated",
)


def finish(snapshot, row, early, drop=None, short_duration=None):
    arrivals, window, revision, _ = row
    if window is None or snapshot["gross_value"] <= snapshot["exercise_cost"]:
        return False
    opening, closing, notice = window
    query = snapshot["fallback_query_tick"]
    if drop == "revision":
        revision = None
    if drop in ("opening", "split"):
        opening = 0
    if drop != "horizon":
        closing = min(closing, snapshot["horizon"])
    work = short_duration if drop == "duration" else snapshot["work_ticks"]
    quotes = [] if drop == "fallback" else [(query, arrivals[1])]
    if early:
        quotes.append((0, arrivals[0]))
    for sent, arrived in quotes:
        completed = max(arrived, opening, notice) + work
        if completed <= closing and (revision is None or sent >= revision or completed < revision):
            return True
    return False


def run_branch(snapshot, row, arm):
    arrivals, window, revision, _ = row
    opening, closing, notice = window if window is not None else (-1, -1, -1)
    query = snapshot["fallback_query_tick"]
    return execute(Task("held-out", 0, 0, 0, query, arrivals[1] - query, arrivals[0], arrivals[0],
                        opening, closing, notice, snapshot["horizon"], snapshot["work_ticks"],
                        -1 if revision is None else revision, False,
                        snapshot["gross_value"], snapshot["exercise_cost"]), arm)


def tariff_terms(snapshot, erase_tariff=False):
    price = 0 if erase_tariff else round(snapshot["packet_price"] * 1000)
    byte_price = round(snapshot["byte_price"] * 1000)
    packets, size = PACKETS[snapshot["seat"]]
    incremental = price * packets + byte_price * size
    surplus = (snapshot["gross_value"] - snapshot["exercise_cost"]) * 1000 - price - byte_price * PACKET_BYTES["commit"]
    return price, byte_price, incremental, surplus


def assess(template, condition):
    snapshot = condition["snapshot"]
    kind = template["kind"]
    early_action = ACTIONS[snapshot["seat"]]
    price, byte_price, incremental, surplus = tariff_terms(snapshot)
    weights, rescues, successes, outcomes = [], [], [], []
    transports, authorization = Counter(), Counter()
    fast_candidates = []
    forecast = snapshot["forecast"]
    short_duration = min(entry["snapshot"]["work_ticks"] for entry in template["conditions"])
    for index, row in enumerate(forecast):
        arrivals, window, revision, count = row
        weights.append(count)
        state = (None if window is None else tuple(window), revision)
        transports[tuple(arrivals)] += count
        authorization[state] += count
        if window is not None:
            fast_candidates.append((arrivals[0], window[2], window[1], index, count))
        closed_form = [finish(snapshot, row, early) for early in (False, True)]
        physical = [run_branch(snapshot, row, action) for action in ("skip", early_action)]
        assert closed_form == [outcome["finished"] is not None for outcome in physical]
        rescues.append(int(closed_form[1]) - int(closed_form[0]))
        successes.append(int(closed_form[1]))
        outcomes.append([outcome["gain"] * 1000 - price * outcome["total_packets"] - byte_price * outcome["bytes"]
                         for outcome in physical])
        assert outcomes[-1][1] - outcomes[-1][0] == rescues[-1] * surplus - incremental

    signed_count = sum(weight * gain for weight, gain in zip(weights, rescues))
    total = sum(weights)
    independent_count = sum(
        transports[tuple(arrival)] * authorization[(None if window is None else tuple(window), revision)] * gain
        for (arrival, window, revision, _), gain in zip(forecast, rescues)
    )
    assert len({(tuple(arrival), None if window is None else tuple(window), revision)
                for arrival, window, revision, _ in forecast}) == len(forecast)
    score = [Fraction(sum(weight * outcome[arm] for weight, outcome in zip(weights, outcomes)), total * 1000)
             for arm in (0, 1)]
    delta = score[1] - score[0]
    assert delta == Fraction(signed_count * surplus - total * incremental, total * 1000)
    assert delta != 0
    dropped_count = sum(count * (finish(snapshot, row, True, kind, short_duration)
                                 - finish(snapshot, row, False, kind, short_duration))
                        for row, count in zip(forecast, weights))
    _, _, dropped_cost, dropped_surplus = tariff_terms(snapshot, erase_tariff=kind == "tariff")
    choices = {
        "exact_rescue": delta > 0,
        "earliest_notice": min(fast_candidates)[-1] * surplus > total * incremental,
        "best_single_rescue": max(weight * gain for weight, gain in zip(weights, rescues)) * surplus > total * incremental,
        "marginal_independence": independent_count * surplus > total * total * incremental,
        "always_wait": False,
        "always_early": True,
        "unpriced_rescue": signed_count > 0,
        "early_success_only": sum(weight * gain for weight, gain in zip(weights, successes)) * surplus > total * incremental,
        "mechanism_ablated": dropped_count * dropped_surplus > total * dropped_cost,
    }
    return {"corner": condition["corner"], "delta": float(delta), "choices": choices,
            "rescue_cells": sum(gain > 0 for gain in rescues), "rescue_probability": signed_count / total,
            "both_finish_cells": sum(early - rescue for early, rescue in zip(successes, rescues)),
            "neither_finish_cells": len(successes) - sum(successes), "action_utility": list(map(float, score))}


def evaluate(templates):
    result = []
    for template in templates:
        corners = [assess(template, condition) for condition in template["conditions"]]
        expected_early = 2 if template["kind"] in ("opening", "split") else 1
        assert sum(corner["choices"]["exact_rescue"] for corner in corners) == expected_early
        if template["kind"] == "split":
            assert all(corner["rescue_cells"] == 2 for corner in corners)
            assert not any(corner["choices"]["best_single_rescue"] for corner in corners)
        assert all(corner["choices"]["marginal_independence"] == corners[index ^ 1]["choices"]["marginal_independence"]
                   for index, corner in enumerate(corners))
        result.append({"id": template["id"], "kind": template["kind"], "seat": template["seat"], "corners": corners})
    return result


def percentile(xs, probability):
    i = probability * (len(xs) - 1)
    base = int(i)
    return xs[base] + (i - base) * (xs[min(base + 1, len(xs) - 1)] - xs[base])


def contrast(cluster_rows):
    if not cluster_rows:
        return None
    strata = defaultdict(list)
    for index, cluster in enumerate(cluster_rows):
        strata[cluster["kind"]].append(index)
    rng = Random(BOOTSTRAP_SEED)
    resample = [[rng.choice(group) for group in strata.values() for _ in group]
                for _ in range(BOOTSTRAP_DRAWS)]
    out = {}
    for metric in ("accuracy_difference", "utility_difference"):
        values = [row[metric] for row in cluster_rows]
        estimates = sorted(mean(values[i] for i in indices) for indices in resample)
        out[metric] = {"mean": mean(values), "ci95": [percentile(estimates, p) for p in (0.025, 0.975)]}
    return out


def summarize_policy(templates, name):
    clusters, correct_corners, complete_templates = [], 0, 0
    oracle_actions = 0
    shifts = Counter()
    for template in templates:
        corners = template["corners"]
        oracle = [corner["choices"]["exact_rescue"] for corner in corners]
        action = [corner["choices"][name] for corner in corners]
        incorrect = [x != y for x, y in zip(oracle, action)]
        oracle_actions += sum(oracle)
        correct_corners += len(corners) - sum(incorrect)
        complete_templates += not any(incorrect)
        for factor, edges in {"physical": ((0, 2), (1, 3)), "joint_mass": ((0, 1), (2, 3))}.items():
            for i, j in edges:
                shifts[f"{factor}_oracle_reversals"] += oracle[i] != oracle[j]
                shifts[f"{factor}_policy_reversals"] += action[i] != action[j]
                shifts[f"{factor}_matched_reversals"] += oracle[i] != oracle[j] and (action[i], action[j]) == (oracle[i], oracle[j])
        clusters.append({"kind": template["kind"], "accuracy_difference": mean(incorrect),
                         "utility_difference": mean(abs(corner["delta"]) if miss else 0
                                                    for corner, miss in zip(corners, incorrect))})
    return {"correct_corners": correct_corners, "all_correct_templates": complete_templates,
            "optimal_early_corners": oracle_actions, "contrasts_exact_minus_policy": contrast(clusters),
            "intervention_shifts": shifts}


def live_summary(templates, requests):
    records, _ = checked_records(requests)
    templates_by_id = {template["id"]: template for template in templates}
    report = {}
    for provider in PROVIDERS:
        ids = {request["contract"] for request in requests if request["provider"] == provider}
        local = [row for row in records if row["provider"] == provider]
        status = Counter(row["status"] for row in local)
        actions = {}
        response_ids = set()
        for row in local:
            if row["status"] != "scorable":
                continue
            chosen = json.loads(row["content"])
            early = ACTIONS[templates_by_id[row["contract"]]["seat"]]
            assert row["response_id"] not in response_ids and row["response_id"]
            assert row["requested_model"] == PROVIDERS[provider]["model"] and row["returned_model"]
            assert row["finish_reason"] == "stop" and chosen == {"action": row["action"]}
            assert row["action"] in (early, "wait")
            response_ids.add(row["response_id"])
            actions[(row["contract"], row["arm"])] = row["action"] == early
        complete, correct_corners = [], 0
        for template_id in sorted(ids):
            source = templates_by_id[template_id]
            corners = []
            for corner in source["corners"]:
                choice = actions.get((template_id, corner["corner"]))
                if choice is not None:
                    correct_corners += choice == corner["choices"]["exact_rescue"]
                    corners.append(dict(corner, choices=dict(corner["choices"], live=choice)))
            if len(corners) == 4:
                complete.append(dict(source, corners=corners))
        report[provider] = {"assigned_corners": len(ids) * 4, "terminal_statuses": status,
                            "observed_corners": len(actions), "correct_corners_observed": correct_corners,
                            "complete_templates": len(complete),
                            "complete_template_metrics": summarize_policy(complete, "live") if complete else None,
                            "returned_models": Counter(row["returned_model"] for row in local if row.get("returned_model")),
                            "reported_tokens": {key: sum((row.get("usage") or {}).get(key, 0) for row in local)
                                                for key in ("prompt_tokens", "completion_tokens", "total_tokens")}}
    return report


def main():
    templates, requests = verify()
    evaluation = evaluate(templates)
    subsets = {"all": evaluation, **{kind: [row for row in evaluation if row["kind"] == kind] for kind in KINDS}}
    summary = {name: {policy: summarize_policy(subset, policy) for policy in BASELINES}
               for name, subset in subsets.items()}
    corners = [corner for template in evaluation for corner in template["corners"]]
    result = {"templates": len(templates), "corners": len(corners), "bootstrap_draws": BOOTSTRAP_DRAWS,
              "branches_compared": len(corners) * 8, "minimum_absolute_margin": min(abs(c["delta"]) for c in corners),
              "observed_branch_types": {"rescue": sum(c["rescue_cells"] for c in corners),
                                        "both_finish": sum(c["both_finish_cells"] for c in corners),
                                        "neither_finish": sum(c["neither_finish_cells"] for c in corners)},
              "policy_comparisons": summary, "optional_live_panel": live_summary(evaluation, requests)}
    payload = json.dumps(result, sort_keys=True, indent=2).encode() + b"\n"
    (ROOT / "results.json").write_bytes(payload)
    print(f"Verified {len(corners)} optima and scored {len(templates)} held-out clusters.")


if __name__ == "__main__":
    main()
