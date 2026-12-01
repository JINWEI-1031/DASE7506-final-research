"""Generate and verify the prospective fixed-price panel."""
from collections import Counter
from datetime import datetime, timezone
from fractions import Fraction
from hashlib import sha256
from itertools import product
import argparse
import json
from pathlib import Path
from random import Random
import sys

ROOT = Path(__file__).resolve().parent
SEED = 7506120148
ACTIONS = {"receiver": "ask", "owner": "push"}
EARLY_COST = {"receiver": (2, 160), "owner": (1, 120)}
PROVIDERS = {
    "deepseek": {
        "model": "deepseek-flash", "env": ("DEEPSEEK_API_KEY",),
        "endpoint": "https://api.deepseek.com/chat/completions",
        "body_options": {"thinking": {"type": "disabled"}},
        "source": "https://api-docs.deepseek.com/updates/",
        "mapping_source": "https://api-docs.deepseek.com/quick_start/pricing/",
        "documented_name": "DeepSeek-V4.1-Flash-1017",
    },
    "qwen": {
        "model": "qwen3.8-flash", "env": ("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
        "endpoint": "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions",
        "body_options": {"enable_thinking": False},
        "source": "https://www.qianwenai.com/models/qwen3.8-flash#api-reference",
        "documented_name": "Qwen3.8-Flash",
    },
}
SYSTEM = """Choose the tick-0 legal communication action with the highest expected net utility. Return exactly one JSON object with exactly one key named action. Its value must be one legal action. Do not include any other fields.

The fallback query and quote already scheduled run under either choice. No current quote is cached at tick 0 and no revision occurs. Waiting sends no extra immediate packets. Asking sends an extra query and quote at tick 0. Pushing sends an extra quote at tick 0. The immediate arrival tick is when the extra quote would arrive, and fallback arrival is known.

An authorization is [open tick, last valid commit tick, notice arrival tick]. Work starts after the receiver has a quote and the notice and the window has opened. It finishes after the stated work duration. A commit occurs if work finishes by both the deadline and horizon, and gross value exceeds exercise cost. A successful commit earns gross value minus exercise cost and sends a commit packet. Work that does not commit earns nothing and sends no commit packet. A query, quote, and commit use 40, 120, and 64 bytes, respectively. Every packet also incurs the listed fixed packet price, plus the listed price per byte. The fixed scheduled fallback and authorization packet costs are the same under either choice.

Each forecast row gives the immediate arrival tick, authorization, and frequency count. The joint probability is that row's count divided by the sum of all counts. The rows describe exclusive possible futures. Choose now before the row is realized."""
# Fast-row counts for the fixed rescue, moving rescue at low and high,
# and the second nonrescue state. Slow-row counts are column complements.
PROFILES = (
    (4, 1, 3, 2), (8, 2, 5, 7), (7, 3, 6, 4), (8, 4, 6, 2),
    (6, 2, 5, 7), (9, 3, 7, 5), (7, 1, 5, 9), (6, 3, 5, 8),
)
CELL_ORDER = tuple(product(range(2), range(4)))
LOCKED = (
    "design.py", "score.py", "collect.py", "PROTOCOL.md", "cases.jsonl",
    "requests.jsonl", "hosted_requests.jsonl",
    "../../depth_study/model_information/design.py",
    "../../deepseek_experiment/evaluate.py", "../../deepseek_experiment/simulator.py",
    "../../deepseek_experiment/study.py",
)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def digest(data):
    return sha256(data).hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def write_rows(path, records):
    path.write_bytes(b"".join(encode(record) + b"\n" for record in records))


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def prompt(snapshot):
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": encode(snapshot).decode()}]


def clock_terms(index, rng):
    fast = rng.randint(1, 6)
    work = rng.randint(1, 4)
    near, later = fast + rng.randint(0, 1), fast + rng.randint(2, 4)
    late = later + rng.randint(1, 3)
    fallback, slow = (late, late + (index % 3) + 1)
    if index % 2:
        fallback, slow = slow, fallback
    first_finish = near + work
    second_finish = later + work
    first_notice = near if index % 4 in (0, 3) else (near if near > fast else rng.randint(1, fast))
    second_notice = later
    first_open = rng.randint(0, first_notice)
    second_open = rng.randint(0, second_notice)
    rescue = [
        [first_open, first_finish, first_notice],
        [second_open, second_finish, second_notice],
    ]
    # A dead authorization and an unaffected fallback success have distinct
    # deadline and notice patterns. Column identities alternate across profiles.
    dead_deadline = first_finish + (index % 3 - 1)
    dead_notice = max(1, dead_deadline - work + 1)
    dead = [rng.randint(0, dead_notice), dead_deadline, dead_notice]
    safe_notice = rng.randint(1, fallback + 1)
    safe_finish = max(fallback, safe_notice) + work + (index % 3)
    safe = [rng.randint(0, safe_notice), safe_finish, safe_notice]
    if (index // 2) % 2:
        rescue.reverse()
    neutral = [dead, safe] if (index // 4) % 2 == 0 else [safe, dead]
    return (fast, slow), [*rescue, *neutral], fallback, work, safe_finish + rng.randint(0, 3)


def build():
    rng = Random(SEED)
    cases, requests = [], []
    for index, (fixed, low, high, other) in enumerate(PROFILES):
        contract = f"J{index + 1:02d}"
        seat = tuple(ACTIONS)[index % 2]
        early = ACTIONS[seat]
        packet_count, immediate_bytes = EARLY_COST[seat]
        refund = 10 if index == 0 else rng.randint(8, 14)
        exercise = rng.randint(1, 4)
        col_total = (fixed + low + high + other) // 2
        n = 4 * col_total
        p_mid = Fraction(2 * fixed + low + high, 2 * n)
        price = 1200 if index == 0 else int(round(
            (p_mid * (refund * 1000 - 64) - immediate_bytes) / (packet_count + p_mid), -1
        ))
        delays, authorizations, fallback, work, horizon = clock_terms(index, rng)
        order = rng.sample(CELL_ORDER, len(CELL_ORDER))
        legal = ["wait", early] if index % 4 < 2 else [early, "wait"]
        arm_labels = [f"{v:04x}" for v in rng.sample(range(65536), 4)]
        conditions = []
        q = refund * 1000 - price - 64
        cost = packet_count * price + immediate_bytes
        for arm, (level, layout) in zip(arm_labels, product(("low", "high"), range(2))):
            rescued, displaced = (low, high) if level == "low" else (high, low)
            neutral = (displaced, other) if layout == 0 else (other, displaced)
            fast_counts = (fixed, rescued, *neutral)
            counts = (fast_counts, tuple(col_total - v for v in fast_counts))
            snapshot = {
                "seat": seat, "legal_actions": legal, "fallback_arrival": fallback,
                "fallback_query_tick": rng_fallback_tick(fallback),
                "horizon": horizon, "work_ticks": work,
                "gross_value": refund + exercise, "exercise_cost": exercise,
                "packet_price": price / 1000, "byte_price": 0.001,
                "forecast": {"columns": ["immediate_arrival", "authorization", "count"],
                             "rows": [[delays[i], authorizations[j], counts[i][j]] for i, j in order]},
            }
            weighted_delta_mills = (fixed + rescued) * q - n * cost
            oracle = early if weighted_delta_mills > 0 else "wait"
            conditions.append({
                "arm": arm, "level": level, "layout": layout, "oracle": oracle,
                "total_count": n, "rescue_count": fixed + rescued, "largest_rescue_count": fixed,
                "weighted_delta_mills": weighted_delta_mills, "snapshot": snapshot,
            })
            messages = prompt(snapshot)
            requests.append({"contract": contract, "arm": arm, "messages": messages,
                             "request_sha256": digest(encode(messages))})
        cases.append({"contract": contract, "conditions": conditions})
    rng.shuffle(requests)
    hosted = []
    for request in requests:
        for provider, settings in PROVIDERS.items():
            body = {"model": settings["model"], **settings["body_options"], "temperature": 0,
                    "max_tokens": 96, "response_format": {"type": "json_object"},
                    "messages": request["messages"]}
            hosted.append({**{k: request[k] for k in ("contract", "arm", "request_sha256")},
                           "provider": provider, "body": body, "body_sha256": digest(encode(body))})
    return json.loads(encode([cases, requests, hosted]))


def rng_fallback_tick(fallback):
    return max(1, fallback // 2)


def legacy_evaluator():
    """Load the existing event scheduler and the project's task adapter."""
    from importlib.util import module_from_spec, spec_from_file_location
    source = ROOT.parents[1]
    sys.path.insert(0, str(source / "deepseek_experiment"))
    spec = spec_from_file_location("fixed_price_task_adapter", source / "depth_study/model_information/design.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.task, module.execute_action, module.utility


def verify_design(cases, requests, hosted):
    task, execute, utility = legacy_evaluator()
    messages = {(record["contract"], record["arm"]): record["messages"] for record in requests}
    assert len(cases) == 8 and len(messages) == len(requests) == 32 and len(hosted) == 64
    assert len({r["request_sha256"] for r in requests}) == 32
    assert len({r["body_sha256"] for r in hosted}) == 64
    for record in requests:
        assert record["request_sha256"] == digest(encode(record["messages"]))
    for record in hosted:
        assert record["body_sha256"] == digest(encode(record["body"]))
        assert record["body"]["messages"] == messages[record["contract"], record["arm"]]
    side_order, all_arms, details = Counter(), [], []
    for case in cases:
        contract = case["contract"]
        conditions = case["conditions"]
        assert {(c["level"], c["layout"]) for c in conditions} == set(product(("low", "high"), range(2)))
        common = set()
        price_only, margins_only, single_cell = [], [], []
        pairs = {}
        for c in conditions:
            snapshot = c["snapshot"]
            early = ACTIONS[snapshot["seat"]]
            packet_count, extra_bytes = EARLY_COST[snapshot["seat"]]
            forecast = snapshot["forecast"]["rows"]
            assert messages[contract, c["arm"]] == prompt(snapshot)
            n = sum(count for _, _, count in forecast)
            delay_counts, auth_counts, eu, rescues = Counter(), Counter(), Counter(), {}
            for delay, auth, count in forecast:
                assert count > 0
                delay_counts[delay] += count
                auth_counts[tuple(auth)] += count
                event_task = task(dict(snapshot, receiver_has_current_quote=False), delay, auth)
                outcomes = {a: execute(event_task, a) for a in ("wait", early)}
                commits = {a: outcome["finished"] is not None for a, outcome in outcomes.items()}
                assert not commits["wait"] or commits[early]
                if commits[early] and not commits["wait"]:
                    rescues[delay, tuple(auth)] = count
                for action, outcome in outcomes.items():
                    eu[action] += count * utility(outcome, snapshot["packet_price"]) / n
            assert len(rescues) == 2 and len({auth for _, auth in rescues}) == 2
            assert len(forecast) == 8 and len({(delay, tuple(auth)) for delay, auth, _ in forecast}) == 8
            price = round(snapshot["packet_price"] * 1000)
            c_early = packet_count * price + extra_bytes
            q = (snapshot["gross_value"] - snapshot["exercise_cost"]) * 1000 - price - 64
            delta = Fraction(c["weighted_delta_mills"], 1000 * n)
            assert q > 0 and c_early > 0 and n == c["total_count"]
            assert c["rescue_count"] == sum(rescues.values()) and c["largest_rescue_count"] == max(rescues.values())
            assert c["weighted_delta_mills"] == sum(rescues.values()) * q - n * c_early
            assert abs(float(delta) - (eu[early] - eu["wait"])) < 1e-10
            assert abs(delta) >= Fraction(1, 10)
            assert c["oracle"] == (early if c["level"] == "high" else "wait") == max(eu, key=eu.get)
            common.add(encode([
                {k: v for k, v in snapshot.items() if k != "forecast"},
                list(delay_counts.items()), list(auth_counts.items()),
                [(delay, auth) for delay, auth, _ in forecast],
                max(rescues.values()), sorted(count for _, _, count in forecast),
            ]))
            price_only.append((price, snapshot["byte_price"], c_early, q))
            independent = sum(Fraction(delay_counts[delay] * auth_counts[auth], n * n) for delay, auth in rescues)
            margins_only.append(independent * q > c_early)
            single_cell.append(Fraction(max(rescues.values()), n) * q > c_early)
            pairs[c["level"], c["layout"]] = {(delay, tuple(auth)): count for delay, auth, count in forecast}, rescues
            all_arms.append((c["oracle"] == early, snapshot, c["arm"]))
            details.append({"contract": contract, "arm": c["arm"], "rescue_probability": sum(rescues.values()) / n,
                            "max_rescue_probability": max(rescues.values()) / n, "incremental_cost": c_early / 1000,
                            "net_rescued_commit_value": q / 1000, "incremental_gain": float(delta),
                            "expected_utility": {a: round(v, 12) for a, v in eu.items()},
                            "marginal_product_action": early if margins_only[-1] else "wait",
                            "max_single_action": early if single_cell[-1] else "wait"})
        assert len(common) == len(set(price_only)) == len(set(margins_only)) == len(set(single_cell)) == 1
        for level in ("low", "high"):
            left, l_rescue = pairs[level, 0]
            right, r_rescue = pairs[level, 1]
            assert l_rescue == r_rescue and sum(left[k] != right[k] for k in left) == 4
        snapshot = conditions[0]["snapshot"]
        side_order[snapshot["seat"], snapshot["legal_actions"][0] == "wait"] += 1
    assert set(side_order.values()) == {2} and len(side_order) == 4
    labels = [int(arm, 16) for _, _, arm in all_arms]
    features = {
        "role": [s["seat"] for _, s, _ in all_arms],
        "first_action": [s["legal_actions"][0] for _, s, _ in all_arms],
        "arm_label_threshold": labels,
        "first_displayed_count": [s["forecast"]["rows"][0][2] for _, s, _ in all_arms],
    }
    for pos in range(8):
        features[f"displayed_count_{pos + 1}"] = [s["forecast"]["rows"][pos][2] for _, s, _ in all_arms]
        features[f"sorted_count_{pos + 1}"] = [
            sorted(s["forecast"]["rows"], key=lambda row: (row[0], row[1][1], row[1][2], row[1][0]))[pos][2]
            for _, s, _ in all_arms
        ]
    truths = [buy for buy, _, _ in all_arms]
    label_fits = {}
    for name, xs in features.items():
        group = {x: Counter(y for value, y in zip(xs, truths) if value == x) for x in set(xs)}
        best = sum(max(counts.values()) for counts in group.values())
        if name == "arm_label_threshold":
            best = max(sum(y == (x >= t) for x, y in zip(xs, truths)) for t in xs)
            best = max(best, max(sum(y == (x <= t) for x, y in zip(xs, truths)) for t in xs))
        assert best < len(truths), f"Univariate answer cue: {name}"
        label_fits[name] = best
    return {"templates": len(cases), "scenarios": len(requests), "hosted_requests": len(hosted),
            "minimum_margin": min(abs(d["incremental_gain"]) for d in details),
            "constant_within_template_policy_best_possible_correct": 16,
            "marginal_product_correct": sum(d["marginal_product_action"] == c["oracle"] for d, c in zip(
                details, (c for case in cases for c in case["conditions"]))),
            "largest_rescue_correct": sum(d["max_single_action"] == c["oracle"] for d, c in zip(
                details, (c for case in cases for c in case["conditions"]))),
            "single_feature_max_fit_of_32": label_fits, "conditions": details}


def manifest():
    return {name: digest((ROOT / name).read_bytes().replace(b"\r\n", b"\n")) for name in LOCKED}


def verify():
    lock = json.loads((ROOT / "lock.json").read_bytes())
    if lock["sha256_lf"] != manifest():
        raise ValueError("Frozen experiment hash mismatch")
    cases, requests, hosted = (rows(ROOT / filename) for filename in
                               ("cases.jsonl", "requests.jsonl", "hosted_requests.jsonl"))
    assert [cases, requests, hosted] == build()
    return cases, requests, hosted, verify_design(cases, requests, hosted)


def generate(freeze):
    if (ROOT / "lock.json").exists():
        raise FileExistsError("The experiment is already frozen")
    cases, requests, hosted = build()
    diagnostics = verify_design(cases, requests, hosted)
    for filename, records in zip(("cases.jsonl", "requests.jsonl", "hosted_requests.jsonl"), (cases, requests, hosted)):
        write_rows(ROOT / filename, records)
    if freeze:
        (ROOT / "lock.json").write_bytes(encode({"seed": SEED, "frozen_at_utc": utc_now(),
                                                "sha256_lf": manifest()}) + b"\n")
    return diagnostics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--generate", action="store_true", help="write an unfrozen candidate for review")
    mode.add_argument("--freeze", action="store_true", help="generate and freeze once")
    command = parser.parse_args()
    output = generate(command.freeze) if command.generate or command.freeze else verify()[3]
    print(json.dumps({k: v for k, v in output.items() if k != "conditions"}, indent=2))
