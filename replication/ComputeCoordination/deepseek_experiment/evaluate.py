"""Strict offline replay of cached DeepSeek decisions and simulated arms."""
from collections import Counter, defaultdict
from dataclasses import fields
from itertools import product
from pathlib import Path
from random import Random
from statistics import mean
import argparse
import json

from simulator import Task, execute
from study import (
    ARMS, BOOTSTRAP_DRAWS, BOOTSTRAP_SEED, BYTE_PRICE, MODEL, PACKET_PRICE,
    PRICES, ROOT, option_lists, read_jsonl, task_from_options, verify, write_jsonl,
)

COMPARATORS = ("always_wait", "always_early", "point_forecast", "exact_forecast", "hindsight")
METRICS = ("utility", "committed", "value", "exercise", "total_packets", "bytes", "early")


def utility(outcome, packet_price):
    return round(outcome["gain"] - packet_price * outcome["total_packets"] -
                 BYTE_PRICE * outcome["bytes"], 12)


def execute_action(task, action, trace=False):
    return execute(task, "skip" if action == "wait" else action, trace=trace)


def lower_median(values):
    return values[(len(values) - 1) // 2]


def point_options(observation):
    fallback, immediate, authorization, revision = option_lists(observation)
    auth_live = sorted((a for a in authorization if a is not None), key=lambda a: a[1])
    rev_live = sorted(r for r in revision if r is not None)
    return (
        max(fallback), max(immediate),
        lower_median(auth_live) if 2 * len(auth_live) >= len(authorization) else None,
        lower_median(rev_live) if 2 * len(rev_live) >= len(revision) else None,
    )


def prefer_early(delta):
    return delta > 1e-12


def forecast_policies(case, early):
    obs = case["observation"]

    def advantage(options):
        task = task_from_options(case["case"], obs, options)
        return (utility(execute_action(task, early), PACKET_PRICE) -
                utility(execute_action(task, "wait"), PACKET_PRICE))

    point_delta = advantage(point_options(obs))
    exact_delta = mean(advantage(options) for options in product(*option_lists(obs)))
    return {
        "always_wait": "wait",
        "always_early": early,
        "point_forecast": early if prefer_early(point_delta) else "wait",
        "exact_forecast": early if prefer_early(exact_delta) else "wait",
    }, {"point_forecast": point_delta, "exact_forecast": exact_delta}


def validate_capture(cache, request):
    key = request["request_hash"]
    path = cache / f"{key}.json"
    if not path.is_file():
        raise ValueError(f"Missing capture {request['case']} ({key})")
    raw = json.loads(path.read_text())
    if raw.get("request_hash") != key or raw.get("case") != request["case"]:
        raise ValueError(f"Capture identity differs from frozen request {request['case']}")
    if raw.get("returned_model") != MODEL or not raw.get("id"):
        raise ValueError(f"Unexpected provider model identity {request['case']}")
    if raw.get("finish_reason") != "stop":
        raise ValueError(f"Incomplete provider response {request['case']}")
    action_json = json.loads(raw["content"])
    allowed = json.loads(request["body"]["messages"][1]["content"])["legal_actions"]
    if (not isinstance(action_json, dict) or set(action_json) != {"action"} or
            action_json["action"] not in allowed or raw["action"] != action_json["action"]):
        raise ValueError(f"Invalid response for {request['case']}")
    usage = raw.get("usage")
    if not isinstance(usage, dict) or any(
        type(usage.get(key)) is not int or usage[key] < 0
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    ):
        raise ValueError(f"Missing or invalid usage for {request['case']}")
    return raw


def policy_metrics(outcome, action, price):
    return {
        "utility": utility(outcome, price),
        "committed": int(outcome["finished"] is not None),
        "value": outcome["value"],
        "exercise": outcome["exercise"],
        "total_packets": outcome["total_packets"],
        "bytes": outcome["bytes"],
        "early": int(action != "wait"),
    }


def replay(case, raw):
    early = ARMS[case["seat"]]
    task = Task(**case["realization"])
    choices, forecast_advantage = forecast_policies(case, early)
    choices["deepseek"] = raw["action"]
    arms = {action: execute_action(task, action) for action in ("wait", early)}
    for result in arms.values():
        result.pop("timeline")
    by_price = {}
    for price in PRICES:
        hindsight = max(arms, key=lambda action: utility(arms[action], price))
        choices_here = {**choices, "hindsight": hindsight}
        by_price[str(price)] = {
            policy: policy_metrics(arms[action], action, price)
            for policy, action in choices_here.items()
        }
    choices["hindsight"] = early if by_price[str(PACKET_PRICE)]["hindsight"]["early"] else "wait"
    return {
        "case": case["case"], "seat": case["seat"], "transport": case["transport"],
        "contract": case["contract"], "realization": case["realization"],
        "choices": choices, "conditional_utility_advantage": forecast_advantage,
        "arms": arms, "results": by_price,
    }


def quantile(values, level):
    position = (len(values) - 1) * level
    lo = int(position)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (position - lo)


def paired_intervals(rows):
    strata = defaultdict(list)
    for index, row in enumerate(rows):
        strata[(row["seat"], row["transport"], row["contract"])].append(index)
    rng = Random(BOOTSTRAP_SEED)
    resamples = [
        [rng.choice(indices) for indices in strata.values() for _ in indices]
        for _ in range(BOOTSTRAP_DRAWS)
    ]
    primary = str(PACKET_PRICE)
    estimates = {}
    for policy in COMPARATORS:
        estimates[policy] = {}
        for metric in ("utility", "committed"):
            deltas = [
                row["results"][primary]["deepseek"][metric] - row["results"][primary][policy][metric]
                for row in rows
            ]
            n = len(rows)
            boot = sorted(sum(deltas[index] for index in sample) / n for sample in resamples)
            estimates[policy][metric] = {
                "mean_difference": mean(deltas),
                "ci95": [quantile(boot, 0.025), quantile(boot, 0.975)],
            }
    return estimates


def summarize(rows, records):
    summary = {}
    for seat in ("pooled", *ARMS):
        subset = [row for row in rows if seat == "pooled" or row["seat"] == seat]
        group = {
            "n": len(subset),
            "actions": dict(Counter(row["choices"]["deepseek"] for row in subset)),
            "pairwise_primary": paired_intervals(subset),
            "price_results": {},
        }
        for price in PRICES:
            values = [row["results"][str(price)] for row in subset]
            group["price_results"][str(price)] = {
                policy: {metric: mean(value[policy][metric] for value in values) for metric in METRICS}
                for policy in ("deepseek", *COMPARATORS)
            }
        summary[seat] = group
    usage = Counter()
    for raw in records:
        usage.update({key: value for key, value in raw["usage"].items() if type(value) is int})
    return {
        "model": MODEL, "requests": len(records), "usage_sum": dict(usage),
        "response_identity_counts": dict(Counter(raw["returned_model"] for raw in records)),
        "capture_utc_min": min(raw["captured_at_utc"] for raw in records),
        "capture_utc_max": max(raw["captured_at_utc"] for raw in records),
        "primary_packet_price": PACKET_PRICE, "byte_price": BYTE_PRICE,
        "bootstrap_seed": BOOTSTRAP_SEED, "bootstrap_draws": BOOTSTRAP_DRAWS,
        "groups": summary,
    }


def examples(cases, rows):
    results = [row["results"][str(PACKET_PRICE)] for row in rows]
    selectors = {
        "benefit_over_wait": ("deepseek", "always_wait"),
        "loss_against_wait": ("always_wait", "deepseek"),
        "hindsight_regret": ("hindsight", "deepseek"),
    }
    records = []
    for label, (a, b) in selectors.items():
        delta = [result[a]["utility"] - result[b]["utility"] for result in results]
        index = max(range(len(delta)), key=delta.__getitem__)
        if not prefer_early(delta[index]):
            continue
        row = rows[index]
        task = Task(**row["realization"])
        records.append({
            "label": label, "case": row["case"], "seat": row["seat"],
            "observation": cases[index]["observation"], "realization": row["realization"],
            "score_gap": delta[index], "policies": row["choices"],
            "arm_traces": {action: execute_action(task, action, trace=True) for action in row["arms"]},
        })
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "raw")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    cases, requests = verify()
    records = [validate_capture(args.cache, request) for request in requests]
    if len({raw["id"] for raw in records}) != len(records):
        raise SystemExit("Provider response IDs are not unique.")
    rows = [replay(case, raw) for case, raw in zip(cases, records)]
    summary = summarize(rows, records)
    args.output.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.output / "contracts.jsonl", rows)
    write_jsonl(args.output / "examples.jsonl", examples(cases, rows))
    (args.output / "summary.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode("utf-8"))
    group = summary["groups"]["pooled"]
    print(f"Replayed {len(rows)} contracts. DeepSeek actions: {group['actions']}.")


if __name__ == "__main__":
    main()
