"""Recompute the fixed-price panel and archived outcomes from data, offline."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
import json
from math import isclose
from pathlib import Path


FOLLOWUP = Path(__file__).resolve().parents[1]
EARLY_ACTION = {"receiver": "ask", "owner": "push"}
PRICE_FIELDS = ("seat", "fallback_arrival", "fallback_query_tick", "horizon",
                "work_ticks", "gross_value", "exercise_cost", "packet_price", "byte_price")


def require(condition, description):
    if not condition:
        raise ValueError(description)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def digest(data):
    return sha256(data).hexdigest()


def amount(value):
    return Fraction(str(value))


@dataclass(frozen=True)
class Outcome:
    opens: int
    deadline: int
    notice: int
    arrival: int
    count: int
    wait_finish: int
    early_finish: int
    wait_commit: bool
    early_commit: bool

    @property
    def rescued(self):
        return self.early_commit and not self.wait_commit

    @property
    def auth(self):
        return (self.opens, self.deadline, self.notice)


def run_clock(snapshot, row):
    immediate, (opened, deadline, notice), count = row
    require(all(type(i) is int and i >= 0 for i in (immediate, opened, deadline, notice, count)),
            "Forecast entries must be nonnegative integers")
    require(opened <= deadline, "Authorization cannot open after its deadline")
    fallback_arrival = snapshot["fallback_arrival"]
    work = snapshot["work_ticks"]
    wait_finish = max(fallback_arrival, opened, notice) + work
    early_finish = max(min(immediate, fallback_arrival), opened, notice) + work
    end = min(deadline, snapshot["horizon"])
    profitable = amount(snapshot["gross_value"]) > amount(snapshot["exercise_cost"])
    return Outcome(opened, deadline, notice, immediate, count, wait_finish, early_finish,
                   profitable and wait_finish <= end, profitable and early_finish <= end)


def marginals(outcomes):
    arrivals = Counter()
    authorizations = Counter()
    for row in outcomes:
        arrivals[row.arrival] += row.count
        authorizations[row.auth] += row.count
    return tuple(sorted(arrivals.items())), tuple(sorted(authorizations.items()))


def tradeoff(snapshot, outcomes):
    price = amount(snapshot["packet_price"])
    byte = amount(snapshot["byte_price"])
    early = EARLY_ACTION[snapshot["seat"]]
    query_cost = (2 * price + 160 * byte) if early == "ask" else (price + 120 * byte)
    commit_gain = amount(snapshot["gross_value"]) - amount(snapshot["exercise_cost"]) - price - 64 * byte
    total = sum(row.count for row in outcomes)
    wait_net = sum(row.count * commit_gain for row in outcomes if row.wait_commit) / total
    early_net = sum(row.count * commit_gain for row in outcomes if row.early_commit) / total - query_cost
    return query_cost, commit_gain, early_net - wait_net


@dataclass(frozen=True)
class Corner:
    contract: str
    arm: str
    level: str
    layout: int
    snapshot: dict
    outcomes: tuple
    total: int
    rescued: int
    max_cell: int
    query_cost: Fraction
    commit_gain: Fraction
    delta: Fraction
    action: str

    @property
    def key(self):
        return self.contract, self.arm


def compute_corner(contract, condition):
    snapshot = condition["snapshot"]
    forecast = snapshot["forecast"]
    require(forecast["columns"] == ["immediate_arrival", "authorization", "count"],
            "Unexpected forecast column definition")
    early = EARLY_ACTION[snapshot["seat"]]
    require(sorted(snapshot["legal_actions"]) == sorted((early, "wait")), "Unexpected legal actions")
    require(0 <= snapshot["fallback_query_tick"] < snapshot["fallback_arrival"],
            "Invalid scheduled fallback request")
    require(snapshot["work_ticks"] > 0 and snapshot["horizon"] > 0, "Invalid work time or horizon")
    outcomes = tuple(run_clock(snapshot, row) for row in forecast["rows"])
    require(len(outcomes) == 8 and len({(row.arrival, row.auth) for row in outcomes}) == 8,
            "Forecast does not have eight distinct joint states")
    delay_marginal, auth_marginal = marginals(outcomes)
    require(len(delay_marginal) == 2 and len(auth_marginal) == 4,
            "Forecast must be the full two-by-four joint table")
    total = sum(row.count for row in outcomes)
    rescued = sum(row.count for row in outcomes if row.rescued)
    max_cell = max((row.count for row in outcomes if row.rescued), default=0)
    require(total > 0 and all(not row.wait_commit or row.early_commit for row in outcomes),
            "Joint counts must carry mass and earlier delivery cannot prevent a commit")
    query_cost, commit_gain, delta = tradeoff(snapshot, outcomes)
    require(abs(delta) >= Fraction(1, 10), f"{contract}/{condition['arm']} is too close to indifference")
    action = early if delta > 0 else "wait"
    require(condition["oracle"] == action, f"{contract}/{condition['arm']} has an incorrect frozen action")
    for field, expected in (("rescue_count", rescued), ("largest_rescue_count", max_cell),
                            ("total_count", total), ("weighted_delta_mills", delta * total * 1000)):
        require(condition[field] == expected, f"{contract}/{condition['arm']} differs in {field}")
    return Corner(contract, condition["arm"], condition["level"], condition["layout"], snapshot,
                  outcomes, total, rescued, max_cell, query_cost, commit_gain, delta, action)


def match_contract(corners):
    coordinates = {(row.level, row.layout): row for row in corners}
    require(coordinates.keys() == {("low", 0), ("high", 0), ("low", 1), ("high", 1)},
            "Contract does not have exactly the four factorial corners")
    first = corners[0]
    expected_nontable = {k: v for k, v in first.snapshot.items() if k != "forecast"}
    expected_cells = {(row.arrival, row.auth) for row in first.outcomes}
    expected_wait = sum(row.count for row in first.outcomes if row.wait_commit)
    for corner in corners:
        require({k: v for k, v in corner.snapshot.items() if k != "forecast"} == expected_nontable,
                f"{first.contract} changes factors outside the table")
        require({(row.arrival, row.auth) for row in corner.outcomes} == expected_cells,
                f"{first.contract} changes the joint-state identities")
        require(marginals(corner.outcomes) == marginals(first.outcomes),
                f"{first.contract} changes arrival or authorization marginal")
        require(Fraction(corner.max_cell, corner.total) == Fraction(first.max_cell, first.total),
                f"{first.contract} changes the maximum single rescue-cell probability")
        require(sum(row.count for row in corner.outcomes if row.wait_commit) == expected_wait,
                f"{first.contract} changes fallback commit probability")
        require((corner.action == "wait") == (corner.level == "low"),
                f"{first.contract} does not have the planned action contrast")
    for level in ("low", "high"):
        before, after = (coordinates[level, layout] for layout in (0, 1))
        def active_table(corner):
            return {(row.arrival, row.auth): row.count for row in corner.outcomes if row.rescued}
        before_counts = {(row.arrival, row.auth): row.count for row in before.outcomes}
        after_counts = {(row.arrival, row.auth): row.count for row in after.outcomes}
        require(active_table(before) == active_table(after) and before.delta == after.delta,
                f"{first.contract} changes rescue states in the negative control")
        require(before_counts != after_counts, f"{first.contract} negative control makes no count change")
    return coordinates


def verify_lock(folder, filename, required):
    path = folder / filename
    lock = read_json(path)
    require(required <= lock["sha256_lf"].keys(),
            "Freeze does not include the whole experiment bank")
    for relative, expected in lock["sha256_lf"].items():
        raw = (folder / relative).read_bytes().replace(b"\r\n", b"\n")
        require(digest(raw) == expected, f"Frozen hash mismatch in {relative}")
    return digest(path.read_bytes())


def verify_requests(folder, corners):
    requests = {}
    hashes = set()
    system_prompts = set()
    for row in read_jsonl(folder / "requests.jsonl"):
        key = row["contract"], row["arm"]
        require(key in corners and key not in requests, f"Unknown or repeated request {key}")
        messages = row["messages"]
        require([message["role"] for message in messages] == ["system", "user"],
                "Request must contain one system message and one user message")
        require(json.loads(messages[1]["content"]) == corners[key].snapshot,
                f"Model prompt differs from contract snapshot at {key}")
        system_prompts.add(messages[0]["content"])
        request_hash = row["request_sha256"]
        require(request_hash not in hashes and request_hash == digest(canonical(messages)),
                f"Invalid or repeated prompt hash {key}")
        hashes.add(request_hash)
        requests[key] = row
    require(requests.keys() == corners.keys(), "Archived requests do not match panel coordinates")
    require(len(system_prompts) == 1, "System message varies across the panel")
    return requests


def verify_hosted_requests(folder, requests):
    seen = {}
    for row in read_jsonl(folder / "hosted_requests.jsonl"):
        key = row["contract"], row["arm"]
        provider = row["provider"]
        require(key in requests and provider in ("deepseek", "qwen") and (provider, key) not in seen,
                f"Unknown or repeated hosted request entry: {provider}/{key}")
        body = row["body"]
        require(body["messages"] == requests[key]["messages"] and
                row["request_sha256"] == requests[key]["request_sha256"] and
                row["body_sha256"] == digest(canonical(body)),
                f"Hosted body or hash differs at {provider}/{key}")
        model = {"deepseek": "deepseek-flash", "qwen": "qwen3.8-flash"}[provider]
        require(body["model"] == model and body["temperature"] == 0 and
                body["response_format"] == {"type": "json_object"},
                f"Hosted model or decoding settings differ at {provider}/{key}")
        seen[provider, key] = row
    require(len(seen) == 2 * len(requests), "A provider request is missing")
    return seen


def design_report(contracts):
    corners = [corner for conditions in contracts.values() for corner in conditions.values()]
    return {
        "contracts": len(contracts),
        "corners": len(corners),
        "roles": dict(Counter(conditions["low", 0].snapshot["seat"] for conditions in contracts.values())),
        "minimum_absolute_margin": float(min(abs(corner.delta) for corner in corners)),
        "same_price_and_other_non_forecast_fields_by_contract": True,
        "same_arrival_and_authorization_marginals_by_contract": True,
        "same_maximum_single_rescue_cell_probability_by_contract": True,
        "same_fallback_commit_probability_by_contract": True,
        "negative_controls_change_counts_without_changing_rescue_cells_or_delta": True,
        "corner_details": [
            {
                "contract": corner.contract,
                "arm": corner.arm,
                "level": corner.level,
                "layout": corner.layout,
                "role": corner.snapshot["seat"],
                "packet_price": corner.snapshot["packet_price"],
                "wait_commit_frequency": sum(row.count for row in corner.outcomes if row.wait_commit),
                "early_commit_frequency": sum(row.count for row in corner.outcomes if row.early_commit),
                "rescue_frequency": corner.rescued,
                "maximum_single_rescue_cell_frequency": corner.max_cell,
                "forecast_frequency": corner.total,
                "query_cost": float(corner.query_cost),
                "net_commit_gain": float(corner.commit_gain),
                "early_minus_wait": float(corner.delta),
                "oracle": corner.action,
            }
            for corner in corners
        ],
    }


def sample(corners, feature):
    return [(row.contract, feature(row), int(row.action != "wait")) for row in corners]


def best_lookup(data):
    groups = defaultdict(Counter)
    for _, x, y in data:
        groups[x][y] += 1
    return sum(max(counts.values()) for counts in groups.values())


def best_threshold(data):
    unique = sorted({x for _, x, _ in data})
    cutoffs = [unique[0]] + [(a + b) / 2 for a, b in zip(unique, unique[1:])]
    candidates = [(cutoff, high) for cutoff in cutoffs for high in (0, 1)]
    candidates += [(unique[-1] + 1, high) for high in (0, 1)]
    return max(candidates, key=lambda rule: threshold_correct(data, rule))


def threshold_correct(data, rule):
    cutoff, high = rule
    return sum((high if x >= cutoff else 1 - high) == y for _, x, y in data)


def threshold_diagnostic(corners, feature):
    data = sample(corners, feature)
    rule = best_threshold(data)
    held_out = 0
    for contract in sorted({row[0] for row in data}):
        training = [row for row in data if row[0] != contract]
        testing = [row for row in data if row[0] == contract]
        held_out += threshold_correct(testing, best_threshold(training))
    return {"panel_fit_correct": threshold_correct(data, rule), "threshold": float(rule[0]),
            "buy_if": ">=" if rule[1] else "<", "leave_one_contract_out_correct": held_out}


def rescue_probability(corner):
    return Fraction(corner.rescued, corner.total)


def canonical_rows(corner):
    return sorted(corner.outcomes, key=lambda row: (row.arrival, row.deadline, row.opens, row.notice))


def key_order(value):
    if isinstance(value, dict):
        return tuple((key, key_order(inner)) for key, inner in value.items())
    return ()


def shortcut_report(corners, requests):
    lookup_features = {
        "prices": lambda row: tuple(row.snapshot[key] for key in ("packet_price", "byte_price")),
        "economic_and_clock_fields": lambda row: tuple(row.snapshot[key] for key in PRICE_FIELDS),
        "authorization_and_arrival_marginals": lambda row: marginals(row.outcomes),
        "maximum_rescue_cell_probability": lambda row: Fraction(row.max_cell, row.total),
        "row_order_and_authorization_labels": lambda row: tuple((x.arrival, x.auth) for x in row.outcomes),
        "snapshot_key_order": lambda row: key_order(json.loads(requests[row.key]["messages"][1]["content"])),
        "legal_action_order": lambda row: tuple(row.snapshot["legal_actions"]),
        "count_multiset_without_state_labels": lambda row: tuple(sorted(x.count for x in row.outcomes)),
        "counts_in_presented_order": lambda row: tuple(x.count for x in row.outcomes),
        "all_noncount_features_jointly": lambda row: (
            tuple(row.snapshot[key] for key in PRICE_FIELDS), tuple(row.snapshot["legal_actions"]),
            key_order(json.loads(requests[row.key]["messages"][1]["content"])),
            tuple((x.arrival, x.auth) for x in row.outcomes),
        ),
    }
    thresholds = {}
    for index in range(8):
        thresholds[f"presented_cell_{index + 1}_count"] = threshold_diagnostic(
            corners, lambda row: row.outcomes[index].count)
        thresholds[f"canonical_cell_{index + 1}_count"] = threshold_diagnostic(
            corners, lambda row: canonical_rows(row)[index].count)
    for column in range(4):
        name = f"deadline_rank_{column + 1}"
        thresholds[f"{name}_fast_share"] = threshold_diagnostic(
            corners, lambda row: fast_share(row, column))
    for left, right in combinations(range(4), 2):
        name = f"fast_count_deadline_ranks_{left + 1}_and_{right + 1}"
        thresholds[name] = threshold_diagnostic(
            corners, lambda row: canonical_rows(row)[left].count + canonical_rows(row)[right].count)
    thresholds["rescue_probability_clock_rule"] = threshold_diagnostic(corners, rescue_probability)
    by_role = {role: threshold_diagnostic([row for row in corners if row.snapshot["seat"] == role],
                                          rescue_probability)
               for role in EARLY_ACTION}
    return {
        "corners": len(corners),
        "apparent_lookup_correct": {name: best_lookup(sample(corners, feature))
                                    for name, feature in lookup_features.items()},
        "one_threshold_rules": thresholds,
        "rescue_probability_thresholds_by_role": by_role,
        "warning": "Shortcut scans are descriptive of this designed bank, including the held-out contract fits.",
    }


def fast_share(corner, column):
    rows = canonical_rows(corner)
    fast, slow = rows[column], rows[column + 4]
    require(fast.auth == slow.auth, "Canonical shortcut has mismatched authorization ranks")
    total = fast.count + slow.count
    return Fraction(fast.count, total) if total else Fraction(0)


def score(contracts, actions):
    correct = Counter()
    patterns = Counter()
    missed = []
    regrets = []
    complete_contracts = full_correct = 0
    complete_flips = correct_flips = 0
    complete_controls = unchanged_controls = 0
    flip_breakdown = Counter()
    control_breakdown = Counter()
    shortcut_agreement = {}
    for contract, conditions in contracts.items():
        pattern = []
        for level, layout in (("low", 0), ("high", 0), ("low", 1), ("high", 1)):
            row = conditions[level, layout]
            action = actions.get(row.key)
            if action is None:
                missed.append({"contract": contract, "arm": row.arm})
                pattern.append("?")
                continue
            match = action == row.action
            correct["corners"] += int(match)
            smaller_cell = smaller_rescue_cell(row)
            shortcut_action = ("wait" if smaller_cell <= Fraction(1, 10)
                               else EARLY_ACTION[row.snapshot["seat"]])
            counts = shortcut_agreement.setdefault(contract, {"scorable": 0, "same_action": 0})
            counts["scorable"] += 1
            counts["same_action"] += action == shortcut_action
            regrets.append(Fraction(0) if match else abs(row.delta))
            pattern.append("W" if action == "wait" else "E")
        patterns["".join(pattern)] += 1
        if "?" not in pattern:
            complete_contracts += 1
            full_correct += pattern == ["W", "E", "W", "E"]
        for layout in (0, 1):
            low, high = (actions.get(conditions[level, layout].key) for level in ("low", "high"))
            if low is None or high is None:
                flip_breakdown["missing_endpoint"] += 1
            else:
                complete_flips += 1
                if low != high:
                    success = low == "wait" and high == conditions["high", layout].action
                    flip_breakdown["correct_flip" if success else "reverse_flip"] += 1
                    correct_flips += success
                else:
                    flip_breakdown["always_wait" if low == "wait" else "always_early"] += 1
        for level in ("low", "high"):
            left, right = (actions.get(conditions[level, layout].key) for layout in (0, 1))
            if left is None or right is None:
                control_breakdown["missing_endpoint"] += 1
            else:
                complete_controls += 1
                unchanged_controls += left == right
                control_breakdown["retained" if left == right else "changed"] += 1
    return {
        "assigned_corners": 4 * len(contracts),
        "observed_corners": len(regrets),
        "correct_corners": correct["corners"],
        "assigned_contracts": len(contracts),
        "complete_contracts": complete_contracts,
        "missing_contracts": len(contracts) - complete_contracts,
        "all_four_correct": full_correct,
        "assigned_flips": 2 * len(contracts),
        "complete_flips": complete_flips,
        "correct_direction_flips": correct_flips,
        "flip_breakdown": dict(flip_breakdown),
        "assigned_negative_controls": 2 * len(contracts),
        "complete_negative_controls": complete_controls,
        "unchanged_negative_controls": unchanged_controls,
        "negative_control_breakdown": dict(control_breakdown),
        "mean_observed_regret": float(sum(regrets) / len(regrets)) if regrets else None,
        "missing": missed,
        "pattern_order": ["low_layout0", "high_layout0", "low_layout1", "high_layout1"],
        "action_patterns": dict(patterns),
        "post_hoc_smaller_rescue_cell_rule_agreement_by_contract": shortcut_agreement,
    }


def smaller_rescue_cell(corner):
    cells = [row.count for row in corner.outcomes if row.rescued and row.count > 0]
    require(len(cells) == 2, "The smaller-of-two rule requires exactly two positive-frequency rescue states")
    return Fraction(min(cells), corner.total)


def post_hoc_rescue_cell_analysis(contracts):
    corners = [row for items in contracts.values() for row in items.values()]
    data = sample(corners, smaller_rescue_cell)
    by_level = {
        level: sorted({smaller_rescue_cell(row) for row in corners if row.level == level})
        for level in ("low", "high")
    }
    fits = threshold_diagnostic(corners, smaller_rescue_cell)
    fold_cutoffs = {}
    for contract in contracts:
        train = [row for row in data if row[0] != contract]
        test = [row for row in data if row[0] == contract]
        cutoff, high = best_threshold(train)
        fold_cutoffs[contract] = {"probability": str(cutoff), "buy_if": ">=" if high else "<",
                                  "correct": threshold_correct(test, (cutoff, high))}
    counterexamples = []
    for level, new_price in (("high", Fraction(3, 2)), ("low", Fraction(9, 10))):
        corner = contracts["J01"][level, 0]
        price_change = new_price - amount(corner.snapshot["packet_price"])
        r = rescue_probability(corner)
        new_query_cost = corner.query_cost + 2 * price_change
        new_commit_gain = corner.commit_gain - price_change
        new_delta = r * new_commit_gain - new_query_cost
        counterexamples.append({
            "source_contract": "J01", "source_level": level, "new_packet_price": str(new_price),
            "smaller_rescue_cell_probability": str(smaller_rescue_cell(corner)),
            "rescue_probability": str(r), "new_query_cost": float(new_query_cost),
            "new_commit_gain": float(new_commit_gain), "new_early_minus_wait": float(new_delta),
            "rule_action": "ask" if smaller_rescue_cell(corner) > Fraction(1, 10) else "wait",
            "oracle_action": "ask" if new_delta > 0 else "wait",
        })
    return {
        "registration": "Diagnostic added after the bank was frozen and responses had been inspected.",
        "rule": "Buy only if the smaller of exactly two positive-probability rescue cells exceeds 0.10.",
        "smaller_cell_range": {level: [str(values[0]), str(values[-1])] for level, values in by_level.items()},
        "fixed_strict_threshold_correct": sum((x > Fraction(1, 10)) == y for _, x, y in data),
        "cases": len(data),
        "fitted_threshold": fits,
        "held_out_contracts": fold_cutoffs,
        "external_counterexamples": counterexamples,
    }


def parse_action(content, legal):
    if not isinstance(content, str) or not content.lstrip().startswith("{"):
        return None
    try:
        decision = json.loads(content, object_pairs_hook=list)
    except ValueError:
        return None
    for action in legal:
        if decision == [("action", action)]:
            return action
    return None


def response_action(response, http_status, legal):
    if http_status != 200:
        return None, "no_response"
    if not isinstance(response, dict) or not response.get("id") or not response.get("model"):
        return None, "invalid_provider_envelope"
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return None, "invalid_provider_envelope"
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        return None, "invalid_provider_envelope"
    if message.get("refusal") or choice.get("finish_reason") == "content_filter":
        return None, "refusal"
    if choice.get("finish_reason") != "stop":
        return None, "truncated" if choice.get("finish_reason") == "length" else "incomplete_decision"
    if not isinstance(message.get("content"), str) or not message["content"].strip():
        return None, "empty_decision"
    action = parse_action(message.get("content"), legal)
    return (action, "scorable") if action is not None else (None, "invalid_action_json")


def local_report(folder, contracts, corners, requests, frozen_at):
    path = folder / "raw_responses.jsonl"
    if not path.is_file():
        return None
    manifest = read_json(folder / "request_manifest.json")
    manifest_time = datetime.fromisoformat(manifest["frozen_at_utc"])
    require(frozen_at is not None and manifest_time >= frozen_at, "Local manifest predates the panel freeze")
    request_file = folder / "requests.jsonl"
    require(digest(request_file.read_bytes()) == manifest["request_ledger_sha256"],
            "Local request file differs from its manifest")
    local_requests = {}
    for row in read_jsonl(request_file):
        key = row["contract"], row["arm"]
        require(key in requests and key not in local_requests and
                row["request"]["messages"] == requests[key]["messages"] and
                row["request_sha256"] == requests[key]["request_sha256"] and
                row["request_body_sha256"] == digest(canonical(row["request"])),
                f"Local frozen request differs from the shared panel at {key}")
        local_requests[key] = row
    require(local_requests.keys() == requests.keys(), "Local request ledger omits panel prompts")
    claims_path = folder / "attempts.jsonl"
    claims = {}
    for row in read_jsonl(claims_path):
        key = row["contract"], row["arm"]
        require(key not in claims and key in local_requests and
                all(row[field] == local_requests[key][field] for field in
                    ("ordinal", "request_sha256", "request_body_sha256")) and
                datetime.fromisoformat(row["started_at_utc"]) >= manifest_time,
                f"Invalid local attempt claim at {key}")
        claims[key] = row
    actions = {}
    attempted = set()
    received = 0
    counts = Counter()
    response_ids = set()
    returned_models = Counter()
    for row in read_jsonl(path):
        key = row["contract"], row["arm"]
        require(key in claims and key not in attempted, f"Unknown or repeated local response {key}")
        require(all(row[field] == claims[key][field] for field in
                    ("ordinal", "request_sha256", "request_body_sha256", "started_at_utc")),
                f"Local response does not identify the frozen prompt at {key}")
        attempted.add(key)
        response = row.get("response")
        raw = row.get("response_body_utf8")
        if response is not None and raw is not None:
            require(json.loads(raw) == response, f"Local response body differs from parsed response at {key}")
        action, status = response_action(response, row.get("http_status"), corners[key].snapshot["legal_actions"])
        if status == "no_response":
            status = row.get("status", "transport_error")
        if action is not None:
            require(not row.get("error"), f"Local response at {key} declares both completion and error")
            actions[key] = action
        if row["http_status"] == 200 and isinstance(response, dict):
            received += 1
            identifier = response.get("id")
            if identifier:
                require(identifier not in response_ids, "Repeated local response ID")
                response_ids.add(identifier)
            model = response.get("model")
            if model:
                returned_models[model] += 1
        counts[status] += 1
    counts["capture_interrupted"] = len(claims) - len(attempted)
    counts["no_attempt"] = len(requests) - len(claims)
    capture_path = folder / "capture.json"
    if capture_path.is_file():
        capture = read_json(capture_path)
        if capture.get("completed_at_utc"):
            require(capture["manifest_sha256"] == digest((folder / "request_manifest.json").read_bytes())
                    and capture["attempts_sha256"] == digest(claims_path.read_bytes())
                    and capture["raw_sha256"] == digest(path.read_bytes()),
                    "The completed local archive differs from its completion manifest")
    return {
        "archive_sha256": digest(path.read_bytes()),
        "attempts": len(claims),
        "received_conditions": received,
        "status": {key: count for key, count in counts.items() if count},
        "returned_models": dict(returned_models),
        "metrics": score(contracts, actions),
    }


def verify_continuation(folder, hosted_requests, initial_claims, initial_records, original_freeze):
    prefix = "deepseek_continuation"
    lockfile = folder / f"{prefix}_lock.json"
    if not lockfile.is_file():
        return None
    lock = read_json(lockfile)
    required = {"lock.json", "hosted_attempts.jsonl", "hosted_records.jsonl",
                "hosted_session.json", "hosted_failure.json", "DEEPSEEK_CONTINUATION.md",
                "deepseek_resume.py", f"{prefix}_requests.jsonl"}
    require(required <= lock["sha256_lf"].keys(), "Continuation does not commit to both collection stages")
    lock_hash = verify_lock(folder, lockfile.name, required)
    lock_time = datetime.fromisoformat(lock["frozen_at_utc"])
    require(original_freeze < lock_time, "Continuation freeze must come after the original freeze")
    first_claims = [row for row in initial_claims if row["provider"] == "deepseek"]
    first_records = [row for row in initial_records if row["provider"] == "deepseek"]
    frozen_order = [row for (provider, _), row in hosted_requests.items() if provider == "deepseek"]
    require(len(first_claims) == len(first_records) == 19 and len(frozen_order) == 32,
            "Continuation expects 19 completed DeepSeek requests before the stopped session")
    require(all(row["attempt"] == 1 for row in first_claims + first_records) and
            [row["body_sha256"] for row in first_claims] == [row["body_sha256"] for row in frozen_order[:19]]
            == [row["body_sha256"] for row in first_records],
            "Original DeepSeek collection and terminal records must match the first 19 frozen requests")
    require(all(datetime.fromisoformat(row["finished_at_utc"]) <= lock_time for row in initial_records),
            "Original ledger contains a result after the continuation freeze")
    continuation_requests = read_jsonl(folder / f"{prefix}_requests.jsonl")
    require(continuation_requests == frozen_order[19:] and
            lock["assigned_deepseek_conditions"] == len(continuation_requests) == 13,
            "Continuation request file must be the ordered suffix of the frozen DeepSeek set")
    claims_file = folder / f"{prefix}_attempts.jsonl"
    records_file = folder / f"{prefix}_records.jsonl"
    claims = read_jsonl(claims_file) if claims_file.is_file() else []
    records = read_jsonl(records_file) if records_file.is_file() else []
    require(len(records) <= len(claims) <= len(continuation_requests) and
            [row["body_sha256"] for row in claims] == [row["body_sha256"] for row in
                                                     continuation_requests[:len(claims)]] and
            [row["body_sha256"] for row in records] == [row["body_sha256"] for row in claims[:len(records)]],
            "Continuation ledger does not follow the unused request suffix in frozen order")
    require(all(row["provider"] == "deepseek" and row["attempt"] == 1 and
                datetime.fromisoformat(row["attempted_at_utc"]) >= lock_time for row in claims),
            "Continuation must start after its freeze with one attempt per unused DeepSeek request")
    return {
        "continuation_lock_sha256": lock_hash, "frozen_at_utc": lock["frozen_at_utc"],
        "initial_assigned": len(first_claims), "continuation_assigned": len(continuation_requests),
        "continuation_attempted": len(claims), "continuation_terminal_records": len(records),
        "continuation_records_sha256": digest(records_file.read_bytes()) if records_file.is_file() else None,
        "claims": claims, "records": records,
    }


def hosted_report(folder, contracts, corners, hosted_requests, frozen_at, initial_only=False):
    path = folder / "hosted_records.jsonl"
    if not path.is_file():
        return None
    attempts = defaultdict(list)
    claims_file = folder / "hosted_attempts.jsonl"
    initial_claim_rows = read_jsonl(claims_file)
    initial_record_rows = read_jsonl(path)
    continuation = None if initial_only else verify_continuation(
        folder, hosted_requests, initial_claim_rows, initial_record_rows, frozen_at)
    previous_claims = initial_claim_rows if continuation is None else initial_claim_rows + continuation["claims"]
    record_rows = initial_record_rows if continuation is None else initial_record_rows + continuation["records"]
    claims = {}
    for row in previous_claims:
        key = row["contract"], row["arm"]
        provider = row["provider"]
        claim_id = provider, key, row["attempt"]
        require(claim_id not in claims and row["attempt"] in (1, 2), "Repeated or invalid hosted attempt")
        request = hosted_requests.get((provider, key))
        require(request is not None and
                all(row[key] == request[key] for key in ("request_sha256", "body_sha256")) and
                frozen_at is not None and datetime.fromisoformat(row["attempted_at_utc"]) >= frozen_at,
                f"Hosted attempt does not identify the frozen prompt at {key} for {provider}")
        claims[claim_id] = row
    identifiers = set()
    earliest = {}
    for row in record_rows:
        key = row["contract"], row["arm"]
        provider = row["provider"]
        request = hosted_requests.get((provider, key))
        require(request is not None and row["request_sha256"] == request["request_sha256"] and
                row["body_sha256"] == request["body_sha256"] and row["requested_model"] == request["body"]["model"],
                f"Hosted response does not identify the frozen prompt at {key} for {provider}")
        claim = claims.get((provider, key, row["attempt"]))
        timestamp = datetime.fromisoformat(row["started_at_utc"])
        require(claim is not None and row["attempted_at_utc"] == claim["attempted_at_utc"]
                and datetime.fromisoformat(claim["attempted_at_utc"]) <= timestamp
                <= datetime.fromisoformat(row["finished_at_utc"]),
                f"Hosted response timestamps disagree with the claim at {provider}/{key}")
        previous = attempts[provider, key]
        require(row["attempt"] == len(previous) + 1 and
                (not previous or previous[0][0]["status"] in ("http_transient", "transport_error")),
                f"Unexpected retry at {provider}/{key}")
        earliest.setdefault(provider, timestamp)
        earliest[provider] = min(earliest[provider], timestamp)
        response = row.get("response")
        if row.get("response_body_utf8") is not None:
            require(json.loads(row["response_body_utf8"]) == response,
                    f"Hosted response body differs from parsed response at {provider}/{key}")
        if isinstance(response, dict) and response.get("id"):
            identifier = provider, response["id"]
            require(identifier not in identifiers, f"Repeated {provider} response ID")
            identifiers.add(identifier)
        legal = corners[key].snapshot["legal_actions"]
        action, status = response_action(response, row.get("http_status"), legal)
        if status == "no_response":
            status = row["status"]
        attempts[provider, key].append((row, action, status))
    models = {}
    for provider in ("deepseek", "qwen"):
        observed = {key: values for (p, key), values in attempts.items() if p == provider}
        last = {key: values[-1] for key, values in observed.items()}
        claimed = [(key, number) for p, key, number in claims if p == provider]
        require(sum(number == 2 for _, number in claimed) <= 2, f"{provider} exceeded frozen retry cap")
        interrupted = {key for key, number in claimed if number > len(observed.get(key, ()))}
        counts = Counter(status for key, (_, _, status) in last.items() if key not in interrupted)
        counts["capture_interrupted"] = len(interrupted)
        counts["no_attempt"] = len(corners) - len({key for key, _ in claimed})
        requested = Counter(hosted_requests[provider, key]["body"]["model"] for key, number in claimed
                            if number == 1)
        returned = Counter(row["response"]["model"] for row, _, _ in last.values()
                           if row["http_status"] == 200 and isinstance(row.get("response"), dict)
                           and row["response"].get("model"))
        actions = {key: action for key, (_, action, _) in last.items()
                   if action is not None and key not in interrupted}
        models[provider] = {
            "attempts": len(claimed),
            "distinct_requests_attempted": sum(number == 1 for _, number in claimed),
            "received_conditions": sum(row["http_status"] == 200 and isinstance(row.get("response"), dict)
                                       for row, _, _ in last.values()),
            "terminal_record_status": {key: count for key, count in counts.items() if count},
            "requested_models": dict(requested),
            "returned_models": dict(returned),
            "earliest_record_utc": earliest[provider].isoformat() if provider in earliest else None,
            "metrics": score(contracts, actions),
        }
    result = {"archive_sha256": digest(path.read_bytes()), "models": models}
    if continuation is not None:
        info = {key: value for key, value in continuation.items() if key not in ("claims", "records")}
        original_deepseek = {(row["contract"], row["arm"]) for row in initial_claim_rows
                             if row["provider"] == "deepseek"}
        for selected, field in ((original_deepseek, "initial"),
                                (set(corners) - original_deepseek, "continuation")):
            phase = {coordinate: items[-1][1] for (provider, coordinate), items in attempts.items()
                     if provider == "deepseek" and coordinate in selected and items[-1][1] is not None}
            info[f"{field}_metrics"] = score(contracts, phase)
        result["deepseek_continuation"] = info
    return result


SUMMARY_RENAMES = {
    "assigned_conditions": "assigned_corners",
    "scorable_conditions": "observed_corners",
    "correct_conditions": "correct_corners",
    "assigned_templates": "assigned_contracts",
    "complete_templates": "complete_contracts",
    "missing_templates": "missing_contracts",
    "complete_all_correct_templates": "all_four_correct",
    "assigned_reversal_pairs": "assigned_flips",
    "scorable_reversal_pairs": "complete_flips",
    "both_correct_reversal_pairs": "correct_direction_flips",
    "reversal_pair_outcomes": "flip_breakdown",
    "assigned_stability_pairs": "assigned_negative_controls",
    "scorable_stability_pairs": "complete_negative_controls",
    "stable_choices": "unchanged_negative_controls",
    "stability_pair_outcomes": "negative_control_breakdown",
    "mean_utility_loss_scorable": "mean_observed_regret",
}


def verify_published_metrics(path, hosted, local, initial_only=False):
    if not path.is_file():
        return None
    models = dict(hosted["models"]) if hosted is not None else {}
    if local is not None:
        models["local-qwen2.5-1.5b-instruct-q4_k_m"] = local
    report = read_json(path)
    published = report["models"]
    if initial_only and "original_hosted_models" in report:
        published = {**published, **report["original_hosted_models"]}
    require(models.keys() == published.keys(), "Published summary has different model archives")
    for name, model in models.items():
        metrics = model["metrics"]
        expected = {public: metrics[audit] for public, audit in SUMMARY_RENAMES.items()}
        expected.update({
            "reverse_flips": metrics["flip_breakdown"].get("reverse_flip", 0),
            "condition_status_counts": model.get("terminal_record_status", model.get("status")),
            "returned_model_counts": model["returned_models"],
            "attempts": model["attempts"],
            "attempted_conditions": model.get("distinct_requests_attempted", model["attempts"]),
            "received_conditions": model["received_conditions"],
            "mean_utility_loss_all_assigned": (
                metrics["mean_observed_regret"] if metrics["observed_corners"] == metrics["assigned_corners"]
                else None
            ),
            "complete_template_accuracy": (
                metrics["all_four_correct"] / metrics["complete_contracts"] if metrics["complete_contracts"]
                else None
            ),
        })
        for key, value in expected.items():
            given = published[name][key]
            equal = isclose(value, given, rel_tol=0.0, abs_tol=1e-12) if isinstance(value, float) else value == given
            require(equal, f"Published {name} field {key} differs from independent metrics ({given} vs {value})")
    return {"model_count": len(models), "fields_checked_per_model": len(expected),
            "summary_sha256": digest(path.read_bytes())}


def audit(folder, local_folder, allow_candidate=False, initial_only=False):
    lock = folder / "lock.json"
    require(lock.is_file() or allow_candidate, f"No frozen lock at {lock}")
    panel_files = {"cases.jsonl", "requests.jsonl", "hosted_requests.jsonl"}
    freeze_hash = verify_lock(folder, lock.name, panel_files) if lock.is_file() else None
    frozen_at = datetime.fromisoformat(read_json(lock)["frozen_at_utc"]) if freeze_hash else None
    contracts = {}
    corners = {}
    for case in read_jsonl(folder / "cases.jsonl"):
        contract = case["contract"]
        current = [compute_corner(contract, condition) for condition in case["conditions"]]
        require(contract not in contracts and len(current) == 4 and len({c.arm for c in current}) == 4,
                "Unknown factorial structure or repeated contract")
        contracts[contract] = match_contract(current)
        corners.update((corner.key, corner) for corner in current)
    require(len(contracts) == 8 and len(corners) == 32, "Unexpected number of contracts or corners")
    requests = verify_requests(folder, corners)
    hosted_requests = verify_hosted_requests(folder, requests)
    design = design_report(contracts)
    require(design["roles"] == {"owner": 4, "receiver": 4}, "The panel does not have four cases per role")
    hosted = hosted_report(folder, contracts, corners, hosted_requests, frozen_at, initial_only)
    local = local_report(local_folder, contracts, corners, requests, frozen_at)
    published = verify_published_metrics(folder / "results" / "results.json", hosted, local, initial_only)
    result = {
        "frozen_lock_sha256": freeze_hash,
        "cases_sha256": digest((folder / "cases.jsonl").read_bytes()),
        "requests_sha256": digest((folder / "requests.jsonl").read_bytes()),
        "design": design,
        "shortcuts": shortcut_report(list(corners.values()), requests),
        "hosted": hosted,
        "local": local,
        "published_summary_check": published,
    }
    if initial_only:
        if hosted is not None:
            for model in hosted["models"].values():
                model["metrics"].pop("post_hoc_smaller_rescue_cell_rule_agreement_by_contract")
        if local is not None:
            local["metrics"].pop("post_hoc_smaller_rescue_cell_rule_agreement_by_contract")
    else:
        result["post_hoc_smaller_rescue_cell_rule"] = post_hoc_rescue_cell_analysis(contracts)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=FOLLOWUP / "fixed_price")
    parser.add_argument("--local", type=Path, default=FOLLOWUP / "fixed_price_local")
    parser.add_argument("--allow-candidate", action="store_true", help="Allow a draft without a frozen lock")
    parser.add_argument("--initial-only", action="store_true", help="Audit only the initial hosted round and the local run")
    parser.add_argument("--out", type=Path, help="Save the JSON audit to this path")
    args = parser.parse_args()
    result = audit(args.panel, args.local, args.allow_candidate, args.initial_only)
    display = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    if args.out is None:
        print(display, end="")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(display.encode("utf-8"))


if __name__ == "__main__":
    main()
