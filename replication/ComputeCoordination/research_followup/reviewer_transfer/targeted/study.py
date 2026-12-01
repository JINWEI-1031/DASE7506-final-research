"""Freeze, collect once, and score the targeted H55/H56 follow-up."""

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
from random import Random
from statistics import mean
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from cohort_design import ACTIONS, PROVIDERS, SYSTEM, digest, encode, rows, verify as verify_transfer, write_rows
from reproduce import validate_opening_adapter
from retry import endpoint
from run import append, collect, credential, utc_now
from score import assess, tariff_terms

TARGETS = ("H55", "H56")
REQUESTS = ROOT / "requests.jsonl"
ATTEMPTS = ROOT / "attempts.jsonl"
LEDGER = ROOT / "provider_records.jsonl"
LOCK = ROOT / "freeze.json"
RESULTS = ROOT / "results.json"
LOCKED = ("study.py", "PROTOCOL.md", "requests.jsonl", "../freeze.json", "../scoring_amendment.json",
          "../score_heldout.py", "../reproduce.py", "../margin_sensitivity.py")
STOP = {"http_error", "transport_error", "invalid_response", "invalid_sensitive_echo"}
POLICIES = ("exact_joint", "best_single_rescue", "always_early", "price_only")
LEVELS = ("original", "high")


def high_price(template):
    original = template["conditions"]
    floor = int(max(c["snapshot"]["packet_price"] for c in original)) + 1
    limit = min(c["snapshot"]["gross_value"] - c["snapshot"]["exercise_cost"] for c in original)
    for price in range(floor, limit):
        matched = deepcopy(original)
        for condition in matched:
            condition["snapshot"]["packet_price"] = price
        if all(tariff_terms(c["snapshot"])[3] > 0 and assess(template, c)["delta"] < 0 for c in matched):
            return matched
    raise ValueError(f"No matched price with positive net commit surplus exists for {template['id']}")


def build():
    templates, prior_requests = verify_transfer()
    validate_opening_adapter()
    plan, requests = {}, []
    for template in (t for t in templates if t["id"] in TARGETS):
        key = template["id"]
        early = ACTIONS[template["seat"]]
        for level, conditions in zip(LEVELS, (template["conditions"], high_price(template))):
            for condition in conditions:
                corner = condition["corner"]
                arm = f"{level}_{corner}"
                computed = assess(template, condition)
                joint = computed["choices"]["exact_rescue"]
                single = computed["choices"]["best_single_rescue"]
                plan[key, arm] = {
                    "contract": key, "corner": corner, "price_level": level,
                    "packet_price": condition["snapshot"]["packet_price"], "early_action": early,
                    "bin": "high_price" if level == "high" else "disagree" if joint != single else "agree",
                    "incremental_gain_early_minus_wait": computed["delta"],
                    "expected_utility": dict(zip(("wait", early), computed["action_utility"])),
                    "policies": dict(zip(POLICIES, (joint, single, True, level == "original"))),
                }
                for provider, settings in PROVIDERS.items():
                    body = {"model": settings["model"], **settings["thinking"], "temperature": 0,
                            "max_tokens": 96, "response_format": {"type": "json_object"},
                            "messages": [{"role": "system", "content": SYSTEM},
                                         {"role": "user", "content": encode(condition["snapshot"]).decode()}]}
                    requests.append({"provider": provider, "contract": key, "arm": arm,
                                     "request_sha256": digest(encode(body)), "body": body})
    hashes = {r["request_sha256"] for r in requests}
    if (len(hashes) != 32 or len(requests) != 32 or hashes.intersection(r["request_sha256"] for r in prior_requests)
            or Counter(r["bin"] for r in plan.values()) != {"disagree": 4, "agree": 4, "high_price": 8}
            or any(r["policies"]["exact_joint"] != r["policies"]["price_only"] for r in plan.values())):
        raise ValueError("Targeted coordinates, price checks or request budget differ from the protocol")
    Random(7506032256).shuffle(requests)
    return plan, requests


def manifest():
    return {p: digest((ROOT / p).read_bytes().replace(b"\r\n", b"\n")) for p in LOCKED}


def write_json(path, value):
    path.write_bytes(json.dumps(value, indent=2, sort_keys=True).encode() + b"\n")


def write_frozen(requests):
    if any(p.exists() for p in (LOCK, REQUESTS, ATTEMPTS, LEDGER)):
        raise SystemExit("The target batch already has a freeze, requests or an acquisition ledger")
    write_rows(REQUESTS, requests)
    write_json(LOCK, {"frozen_at_utc": utc_now(), "sha256_lf": manifest()})


def read_records(requests):
    expected = {r["request_sha256"]: r for r in requests}
    claims = rows(ATTEMPTS) if ATTEMPTS.exists() else []
    records = rows(LEDGER) if LEDGER.exists() else []
    indexes = []
    stopped = set()
    for data in (claims, records):
        found = {}
        for record in data:
            h = record["request_sha256"]
            request = expected.get(h)
            if h in found or request is None or any(record[k] != request[k] for k in ("provider", "contract", "arm")):
                raise ValueError("Ledger contains an unknown, duplicate or mismatched request")
            found[h] = record
        indexes.append(found)
    claimed, recorded = indexes
    if recorded.keys() - claimed.keys():
        raise ValueError("A response exists without a preceding attempt claim")
    if list(claimed) != [h for h in expected if h in claimed] or list(recorded) != [h for h in claimed if h in recorded]:
        raise ValueError("Acquisition coordinates differ from the frozen request order")
    for claim in claims:
        provider = claim["provider"]
        record = recorded.get(claim["request_sha256"])
        if provider in stopped or (record and record["requested_model"] != PROVIDERS[provider]["model"]):
            raise ValueError("Acquisition proceeded beyond a provider stop or mismatched model")
        if record is None or record["status"] in STOP:
            stopped.add(provider)
    return claims, records


def acquire(requests):
    settings = {p: val.copy() for p, val in PROVIDERS.items()}
    settings["qwen"]["endpoint"] = endpoint(os.environ.get("QWEN_API_REGION", "").strip(),
                                            os.environ.get("QWEN_WORKSPACE_ID", "").strip())
    keys = {p: credential(value) for p, value in settings.items()}
    if not all(keys.values()):
        raise SystemExit("This single acquisition requires both existing provider configurations")
    with ATTEMPTS.open("xb"):
        pass
    stopped = set()
    for request in requests:
        provider = request["provider"]
        if provider in stopped:
            continue
        claim = {k: request[k] for k in ("provider", "request_sha256", "contract", "arm")}
        append(ATTEMPTS, {**claim, "attempted_at_utc": utc_now()})
        try:
            record = collect(request, settings[provider], keys[provider])
        except (AttributeError, IndexError, KeyError, TypeError):
            record = {**claim, "captured_at_utc": utc_now(), "requested_model": settings[provider]["model"],
                      "endpoint": settings[provider]["endpoint"], "status": "invalid_response"}
        append(LEDGER, record)
        if record["status"] in STOP:
            stopped.add(provider)


def observed_action(record, legal):
    if (not record or record["status"] != "scorable" or record["finish_reason"] != "stop"
            or record.get("refusal") or record.get("http_status") != 200 or not record.get("response_id")):
        return None
    try:
        value = json.loads(record["content"], object_pairs_hook=list)
    except (ValueError, TypeError):
        return None
    action = record["action"]
    return action if action in legal and value == [("action", action)] else None


def outcome(corner, record):
    action = observed_action(record, corner["expected_utility"])
    utilities = corner["expected_utility"]
    policy_actions = {p: corner["early_action"] if early else "wait" for p, early in corner["policies"].items()}
    score = utilities[action] if action is not None else None
    return {**corner, "provider_status": record["status"] if record else "missing", "observed_action": action,
            "policy_actions": policy_actions, "expected_utility_observed": score,
            "utility_observed_minus_policy": {p: score - utilities[a] if score is not None else None
                                             for p, a in policy_actions.items()}}


def summarize(corners):
    observed = [r for r in corners if r["observed_action"] is not None]
    return {
        "assigned_corners": len(corners), "scorable_corners": len(observed),
        "observed_actions": dict(Counter(r["observed_action"] for r in observed)),
        "wrong_choices": [{"contract": r["contract"], "corner": r["corner"], "price_level": r["price_level"],
                           "action": r["observed_action"], "oracle": r["policy_actions"]["exact_joint"],
                           "regret": -r["utility_observed_minus_policy"]["exact_joint"]}
                          for r in observed if r["observed_action"] != r["policy_actions"]["exact_joint"]],
        "policy_comparisons": {p: {
            "policy_correct_corners_all_assigned": sum(r["policy_actions"][p] == r["policy_actions"]["exact_joint"] for r in corners),
            "observed_action_matches_policy": sum(r["observed_action"] == r["policy_actions"][p] for r in observed),
            "observed_matches_policy_on_every_assigned_corner": all(r["observed_action"] == r["policy_actions"][p] for r in corners),
            "mean_utility_observed_minus_policy_matched": mean(r["utility_observed_minus_policy"][p] for r in observed) if observed else None,
        } for p in POLICIES},
    }


def score_results(plan, requests, claims, records):
    index = {(r["provider"], r["contract"], r["arm"]): r for r in records}
    providers = {}
    for provider in PROVIDERS:
        corners = [outcome(corner, index.get((provider, *coordinate))) for coordinate, corner in plan.items()]
        providers[provider] = {
            "requested_model": PROVIDERS[provider]["model"],
            "returned_model_counts": dict(Counter(r["returned_model"] for r in records
                                                  if r["provider"] == provider and r.get("returned_model"))),
            "terminal_statuses": dict(Counter(r["provider_status"] for r in corners)),
            "groups": {"all": summarize(corners), "original": summarize([r for r in corners if r["price_level"] == "original"]),
                       **{group: summarize([r for r in corners if r["bin"] == group])
                          for group in ("disagree", "agree", "high_price")}},
            "corners": corners,
        }
    return {"selected_templates": list(TARGETS), "assigned_provider_requests": len(requests),
            "attempted_requests": len(claims), "terminal_records": len(records),
            "sha256": {path.name: digest(path.read_bytes()) if path.exists() else None
                       for path in (LOCK, REQUESTS, ATTEMPTS, LEDGER)}, "providers": providers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    for name in ("freeze", "verify-only", "collect", "score"):
        modes.add_argument("--" + name, action="store_true")
    args = parser.parse_args()
    plan, requests = build()
    if args.freeze:
        write_frozen(requests)
    locked = json.loads(LOCK.read_bytes())
    if locked["sha256_lf"] != manifest() or rows(REQUESTS) != requests:
        raise SystemExit("The targeted freeze or ordered request bank changed")
    claims, records = read_records(requests)
    if args.collect:
        acquire(requests)
        claims, records = read_records(requests)
    if args.score:
        write_json(RESULTS, score_results(plan, requests, claims, records))
    print(json.dumps({"requests": len(requests), "attempted": len(claims), "terminal_records": len(records),
                      "price_by_template": {template: {level: sorted({r["packet_price"] for r in plan.values()
                                                                     if r["contract"] == template and r["price_level"] == level})
                                                       for level in LEVELS} for template in TARGETS}}, sort_keys=True))


if __name__ == "__main__":
    main()
