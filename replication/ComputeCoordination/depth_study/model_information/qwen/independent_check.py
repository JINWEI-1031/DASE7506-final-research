"""Independent closed-form scoring of matching frozen DeepSeek and Qwen requests."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
from statistics import mean

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
MODELS = {"deepseek": "deepseek-flash", "qwen": "qwen3.8-flash"}
MODES = ("marginal", "reference", "joint_a", "joint_b")
TOKEN_KEYS = ("prompt_tokens", "completion_tokens", "total_tokens")
EPS = 1e-12


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def digest(value):
    return sha256(encode(value)).hexdigest()


def get(path):
    return json.loads(path.read_bytes())


def checked_lines(folder, name, lock):
    stream = (folder / name).read_bytes()
    hashes = lock.get("files_sha256", lock.get("sha256"))
    assert sha256(stream).hexdigest() == hashes[name]
    return [json.loads(line) for line in stream.splitlines() if line]


def load(panel, qwen_raw):
    folder = STUDY if panel == "information" else STUDY / panel
    lock = get(folder / "lock.json")
    cases = checked_lines(folder, "cases.jsonl", lock)
    requests = checked_lines(folder, "requests.jsonl", lock)
    observed = {tag: {} for tag in MODELS}
    stats = {tag: Counter() for tag in MODELS}
    ids = {tag: set() for tag in MODELS}
    prices = {}
    qwen_paths = set()
    for row in requests:
        case = row["case"]
        original = row["body"]
        source = row["request_hash"]
        assert digest(original) == source
        qwen_request = dict(original, model=MODELS["qwen"], enable_thinking=False)
        assert qwen_request.pop("thinking") == {"type": "disabled"}
        qwen_hash = digest(qwen_request)
        prompt = json.loads(original["messages"][1]["content"])
        if "packet_price" in prompt:
            prices[case] = prompt["packet_price"]
        qwen_path = qwen_raw / panel / f"{qwen_hash}.json"
        qwen_paths.add(qwen_path)
        paths = {"deepseek": folder / "raw" / f"{source}.json", "qwen": qwen_path}
        for tag, path in paths.items():
            r = get(path)
            if tag == "qwen":
                assert (r["panel"], r["source_request_hash"], r["request_hash"], r["status"]) == (
                    panel, source, qwen_hash, "valid")
            else:
                assert r["request_hash"] == source
            assert r["case"] == case and r["finish_reason"] == "stop"
            assert r["requested_model"] == r["returned_model"] == MODELS[tag]
            assert r["id"] and r["id"] not in ids[tag]
            ids[tag].add(r["id"])
            action = r["action"]
            assert json.loads(r["content"]) == {"action": action} and action in prompt["legal_actions"]
            usage = r["usage"]
            assert all(type(usage[k]) is int and usage[k] >= 0 for k in TOKEN_KEYS)
            assert usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
            for k in TOKEN_KEYS:
                stats[tag][k] += usage[k]
            stats[tag]["valid_requests"] += 1
            stats[tag]["total_attempts"] += r["attempts"]
            observed[tag][case] = action
    assert len(cases) == lock["templates"] and len(requests) == lock["requests"]
    assert qwen_paths == set((qwen_raw / panel).glob("*.json"))
    return cases, observed, prices, stats


def net_by_scenario(case, action, delay, authorization, packet_price):
    snap = case["snapshot"]
    followup_quote = snap["fallback_arrival"]
    arrival = min(followup_quote, delay) if action != "wait" else followup_quote
    if snap["receiver_has_current_quote"]:
        arrival = 0
    start, deadline, notice = authorization
    surplus = snap["gross_value"] - snap["exercise_cost"]
    commit = surplus > 0 and max(arrival, start, notice) + snap["work_ticks"] <= min(deadline, snap["horizon"])
    packets = 3 + {"wait": 0, "push": 1, "ask": 2}[action] + commit
    wire_bytes = 208 + {"wait": 0, "push": 120, "ask": 160}[action] + 64 * commit
    return surplus * commit - packet_price * packets - .001 * wire_bytes


def net(case, counts, price):
    grid = list(product(case["delays"], case["authorization"]))
    assert len(grid) == len(counts) == 4 and all(w > 0 for w in counts)
    assert counts[0] + counts[1] == counts[2] + counts[3]
    assert counts[0] + counts[2] == counts[1] + counts[3]
    return {action: sum(count * net_by_scenario(case, action, delay, auth, price)
                        for count, (delay, auth) in zip(counts, grid)) / sum(counts)
            for action in case["snapshot"]["legal_actions"]}


def best(values):
    early = next(action for action in values if action != "wait")
    return early if values[early] > values["wait"] + EPS else "wait"


def template_info(case, observed):
    worlds = MODES[2:]
    label = case["case"]
    joint = {w: net(case, case["probability_counts"][w], .35) for w in worlds}
    reference = net(case, case["probability_counts"]["reference"], .35)
    for action in reference:
        assert abs(reference[action] - mean(joint[w][action] for w in worlds)) <= EPS
    exact = tuple(best(joint[w]) for w in worlds)
    switch = exact[0] != exact[1]
    assert switch == (case["profile"] == "switch")
    exact_net = mean(joint[w][a] for w, a in zip(worlds, exact))
    constant_net = max(reference.values())
    row = {"case": label, "seat": case["seat"], "profile": case["profile"], "oracle_joint": exact_net,
           "oracle_constant": constant_net, "oracle_value_of_information": exact_net - constant_net}
    for tag, actions in observed.items():
        lookup = {w: actions[f"{label}-{w}"] for w in MODES}
        picks = tuple(lookup[w] for w in worlds)
        matched = mean(joint[w][a] for w, a in zip(worlds, picks))
        swapped = mean(joint[w][a] for w, a in zip(worlds, reversed(picks)))
        if switch:
            switch_shape = ("exact" if picks == exact else "reverse" if picks == exact[::-1]
                            else "constant_wait" if picks[0] == "wait" else "constant_early")
        else:
            switch_shape = "control"
        row[tag] = {"marginal_net": reference[lookup["marginal"]], "reference_net": reference[lookup["reference"]],
                    "joint_net": matched, "swapped_net": swapped, "matched_minus_swapped": matched - swapped,
                    "joint_minus_marginal": matched - reference[lookup["marginal"]],
                    "joint_minus_reference": matched - reference[lookup["reference"]],
                    "joint_regret": exact_net - matched,
                    "marginal_regret_full": exact_net - reference[lookup["marginal"]],
                    "reference_regret_full": exact_net - reference[lookup["reference"]],
                    "marginal_regret_matched": constant_net - reference[lookup["marginal"]],
                    "reference_regret_matched": constant_net - reference[lookup["reference"]],
                    "correct_joint_worlds": sum(a == b for a, b in zip(picks, exact)),
                    "joint_both_worlds_correct": picks == exact,
                    "switch_shape": switch_shape, "actions": lookup}
    return row


def template_price(case, observed, prices):
    label = case["case"]
    scored = sorted((price, key, net(case, case["counts"], price))
                    for key, price in prices.items() if key.split("-")[0] == label)
    assert tuple(p for p, _, _ in scored) == (.1, .55, 1.4)
    exact = tuple(best(v) for _, _, v in scored)
    truth = tuple(max(v.values()) for _, _, v in scored)
    constant = max(mean(v[a] for _, _, v in scored) for a in scored[0][2])
    row = {"case": label, "seat": case["seat"], "profile": case["profile"], "oracle_price_specific": mean(truth),
           "oracle_price_blind": constant, "oracle_value_of_information": mean(truth) - constant}
    for tag, actions in observed.items():
        picks = tuple(actions[k] for _, k, _ in scored)
        payoff = tuple(v[a] for (_, _, v), a in zip(scored, picks))
        sections = {str(p): {"net": y, "regret": u - y, "correct": a == b, "action": a, "optimal_action": b}
                    for (p, _, _), y, u, a, b in zip(scored, payoff, truth, picks, exact)}
        row[tag] = {"net": mean(payoff), "regret": mean(truth) - mean(payoff),
                    "net_minus_price_blind_oracle": mean(payoff) - constant, "correct_actions": sum(a == b for a, b in zip(picks, exact)),
                    "fully_correct": picks == exact, "price_responding": len(set(picks)) > 1,
                    "reverse_transition": any(a == "wait" and b != "wait" for a, b in zip(picks, picks[1:])),
                    "pricewise": sections}
    return row


def bounds(values, resamples):
    n = len(values)
    boot = sorted(sum(values[j] for j in draw) / n for draw in resamples)
    def quantile(p):
        i = p * (len(boot) - 1)
        j = int(i)
        return boot[j] + (boot[j + 1] - boot[j]) * (i - j)
    return {"estimate": mean(values), "ci95": [quantile(.025), quantile(.975)]}


def summary(rows, seed, panel):
    grouped = defaultdict(list)
    for i, r in enumerate(rows):
        grouped[r["seat"], r["profile"]].append(i)
    rng = Random(seed)
    samples = [tuple(rng.choice(indices) for indices in grouped.values() for _ in indices) for _ in range(4000)]
    values = {tag: {} for tag in MODELS}
    for tag in MODELS:
        first = rows[0][tag]
        for name, v in first.items():
            if isinstance(v, (int, float)):
                values[tag][name] = [float(r[tag][name]) for r in rows]
        if panel == "information":
            values[tag]["correct_switch"] = [int(r[tag]["switch_shape"] == "exact") for r in rows]
        else:
            for price in first["pricewise"]:
                for field in ("net", "regret", "correct"):
                    values[tag][f"{price}_{field}"] = [float(r[tag]["pricewise"][price][field]) for r in rows]
    outcomes = {tag: {k: bounds(v, samples) for k, v in metrics.items()} for tag, metrics in values.items()}
    delta = {k: bounds([a - b for a, b in zip(values["qwen"][k], values["deepseek"][k])], samples)
             for k in values["qwen"]}
    answer = {"n": len(rows), "metrics": outcomes, "qwen_minus_deepseek": delta}
    if panel == "information":
        answer["switch_shapes"] = {tag: Counter(r[tag]["switch_shape"] for r in rows) for tag in MODELS}
        answer["oracle_joint"] = mean(r["oracle_joint"] for r in rows)
        answer["oracle_constant"] = mean(r["oracle_constant"] for r in rows)
    else:
        answer["oracle_price_specific"] = mean(r["oracle_price_specific"] for r in rows)
        answer["oracle_price_blind"] = mean(r["oracle_price_blind"] for r in rows)
    return answer


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--qwen-raw", type=Path, default=HERE / "raw")
    ap.add_argument("--output", type=Path, default=HERE / "independent_results")
    args = ap.parse_args()
    outputs, summary_data = {}, {}
    for panel, seed in (("information", 75062632), ("cost_transfer", 75062652)):
        cases, actions, prices, stats = load(panel, args.qwen_raw)
        rows = [template_info(case, actions) if panel == "information" else template_price(case, actions, prices)
                for case in cases]
        outputs[panel] = rows
        groups = {"pooled": summary(rows, seed, panel)}
        for profile in dict.fromkeys(r["profile"] for r in rows):
            groups[profile] = summary([r for r in rows if r["profile"] == profile], seed, panel)
        summary_data[panel] = {"groups": groups, "provider_usage": stats}
    args.output.mkdir(parents=True, exist_ok=True)
    for panel, rows in outputs.items():
        path = args.output / f"{panel}_paired.jsonl"
        path.write_bytes(b"".join(encode(row) + b"\n" for row in rows))
    (args.output / "summary.json").write_bytes((json.dumps(summary_data, indent=2, sort_keys=True) + "\n").encode())
    print("Independently verified and scored both complete provider panels.")


if __name__ == "__main__":
    main()
