"""Offline template-level audit of the frozen blinded model panel."""

from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import mean
import sys

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "blinded_models"
sys.path.insert(0, str(SOURCE))
from audit_fresh import audit  # noqa: E402
from design import ACTIONS, read_rows  # noqa: E402

PROVIDERS = ("deepseek", "qwen")
RULES = ("always_wait", "always_early", "independent_marginals")
DRAWS = 10_000
SEED = 7506120109


def marginal_counts(snapshot):
    arrivals, windows = defaultdict(int), defaultdict(int)
    for arrival, window, count in snapshot["forecast"]["rows"]:
        arrivals[arrival] += count
        windows[tuple(window)] += count
    return arrivals, windows


def independent_decision(snapshot):
    """Evaluate public timing and fees, replacing the joint table by its marginals."""
    arrivals, windows = marginal_counts(snapshot)
    total = sum(arrivals.values())
    work = snapshot["work_ticks"]
    fallback = snapshot["fallback_arrival"]
    gross_net = snapshot["gross_value"] - snapshot["exercise_cost"]
    packet_price = Fraction(str(snapshot["packet_price"]))
    byte_price = Fraction(str(snapshot["byte_price"]))
    packets, bytes_ = (2, 160) if snapshot["seat"] == "receiver" else (1, 120)

    def completes(arrival, window):
        opening, deadline, notice = window
        return max(arrival, opening, notice) + work <= min(snapshot["horizon"], deadline)

    rescue_mass = sum(
        frequency * window_count
        for arrival, frequency in arrivals.items()
        for window, window_count in windows.items()
        if completes(min(arrival, fallback), window) and not completes(fallback, window)
    )
    margin = Fraction(rescue_mass, total ** 2) * (gross_net - packet_price - 64 * byte_price)
    margin -= packets * packet_price + bytes_ * byte_price
    return ACTIONS[snapshot["seat"]] if margin > 0 else "wait"


def contract_rows():
    actions = {
        (record["provider"], record["contract"], record["arm"]): record["action"]
        for record in read_rows(SOURCE / "records.jsonl")
        if record["status"] == "scorable"
    }
    rows = []
    for case in read_rows(SOURCE / "cases.jsonl"):
        conditions = sorted(case["conditions"], key=lambda condition: condition["arm"])
        assert [condition["arm"] for condition in conditions] == ["00", "01", "10", "11"]
        seat = conditions[0]["snapshot"]["seat"]
        row = {"contract": case["contract"], "stratum": case["stratum"], "seat": seat, "corners": []}
        for condition in conditions:
            arm = condition["arm"]
            snapshot = condition["snapshot"]
            early = ACTIONS[snapshot["seat"]]
            choices = {provider: actions[provider, case["contract"], arm] for provider in PROVIDERS}
            choices.update(always_wait="wait", always_early=early,
                           independent_marginals=independent_decision(snapshot))
            margin = condition["delta_20mills"]
            oracle = condition["oracle"]
            assert seat == snapshot["seat"] and oracle == (early if margin > 0 else "wait")
            row["corners"].append({"arm": arm, "early": early, "oracle": oracle,
                                   "margin_20mills": margin, "choices": choices})
        for first, second in ((0, 1), (2, 3)):
            left, right = (conditions[index]["snapshot"] for index in (first, second))
            assert {key: value for key, value in left.items() if key != "forecast"} == {
                key: value for key, value in right.items() if key != "forecast"
            }
            assert left["forecast"]["columns"] == right["forecast"]["columns"]
            assert [entry[:2] for entry in left["forecast"]["rows"]] == [
                entry[:2] for entry in right["forecast"]["rows"]
            ]
            assert marginal_counts(left) == marginal_counts(right)
            assert row["corners"][first]["choices"]["independent_marginals"] == (
                row["corners"][second]["choices"]["independent_marginals"]
            )
        rows.append(row)
    assert 4 * len(rows) * len(PROVIDERS) == len(actions)
    return rows


def regret(corner, strategy):
    return abs(corner["margin_20mills"]) if corner["choices"][strategy] != corner["oracle"] else 0


def metrics(rows, strategy):
    corners = [corner for row in rows for corner in row["corners"]]
    false_early = [c for c in corners if c["oracle"] == "wait" and c["choices"][strategy] == c["early"]]
    false_wait = [c for c in corners if c["oracle"] == c["early"] and c["choices"][strategy] == "wait"]
    n = len(corners)
    signed_interaction = None
    if rows[0]["stratum"] == "notice":
        matched = sum(c["choices"][strategy] == c["early"] == c["oracle"] for c in corners)
        signed_interaction = (matched - len(false_early)) / (n / 2)
    return {
        "exact_corners": n - len(false_early) - len(false_wait),
        "exact_contracts": sum(all(not regret(c, strategy) for c in r["corners"]) for r in rows),
        "early_corners": sum(c["choices"][strategy] == c["early"] for c in corners),
        "early_when_wait_optimal": len(false_early),
        "wait_when_early_optimal": len(false_wait),
        "mean_utility_loss": sum(regret(c, strategy) for c in corners) / (n * 20_000),
        "loss_from_early_when_wait_optimal": sum(abs(c["margin_20mills"]) for c in false_early) / (n * 20_000),
        "loss_from_wait_when_early_optimal": sum(abs(c["margin_20mills"]) for c in false_wait) / (n * 20_000),
        "mean_signed_interaction": signed_interaction,
    }


def orientation_invariant_floor(rows):
    """Minimum possible loss for any choice with the same action at both orientations."""
    pair_rows = []
    for row in rows:
        for starts_at in (0, 2):
            pair = row["corners"][starts_at : starts_at + 2]
            margins = [corner["margin_20mills"] for corner in pair]
            wait_loss = sum(max(margin, 0) for margin in margins)
            early_loss = sum(max(-margin, 0) for margin in margins)
            loss = min(wait_loss, early_loss)
            actual = sum(regret(corner, "independent_marginals") for corner in pair)
            assert actual == loss
            pair_rows.append({"contract": row["contract"], "assignment_or_tariff": starts_at // 2,
                              "pair_minimum_loss_20mills": loss,
                              "best_action": pair[0]["early"] if early_loss < wait_loss else "wait"})
    loss_20mills = sum(pair["pair_minimum_loss_20mills"] for pair in pair_rows)
    return {"loss_20mills": loss_20mills, "mean_utility_loss": loss_20mills / (80_000 * len(rows)),
            "pairs": pair_rows}


def full_template_reference(n):
    probability = 1 / 16
    return {
        "templates": n,
        "fair_independent_binary_guesses_all_four_probability": probability,
        "fair_independent_binary_guesses_expected_full_templates": n * probability,
        "fair_independent_binary_guesses_probability_of_zero_full_templates": (1 - probability) ** n,
        "hypothetical_iid_one_sided_95_upper_after_zero_full_templates": 1 - 0.05 ** (1 / n),
    }


def paired_summary(rows, left, right, endpoint):
    by_seat = defaultdict(list)
    for row in rows:
        diffs = []
        for corner in row["corners"]:
            a, b = regret(corner, left), regret(corner, right)
            diffs.append((b - a) / 20_000 if endpoint == "net_utility" else (not a) - (not b))
        by_seat[row["seat"]].append(mean(diffs))
    values = [value for seat in by_seat.values() for value in seat]
    rng = Random(SEED)
    draws = sorted(
        mean(rng.choice(seat) for seat in by_seat.values() for _ in seat) for _ in range(DRAWS)
    )
    leave_one_out = [mean(values[:i] + values[i + 1:]) for i in range(len(values))]
    return {
        "estimate": mean(values),
        "seat_stratified_bootstrap_95": [draws[249], draws[9749]],
        "leave_one_contract_out_range": [min(leave_one_out), max(leave_one_out)],
        "contracts_where_left_wins_ties_loses": [
            sum(value > 0 for value in values),
            sum(value == 0 for value in values),
            sum(value < 0 for value in values),
        ],
    }


def main():
    verification = audit()
    rows = contract_rows()
    groups = {}
    for stratum in ("notice", "tariff"):
        selected = [row for row in rows if row["stratum"] == stratum]
        groups[stratum] = {
            "contracts": len(selected),
            "corners": 4 * len(selected),
            "orientation_invariant_floor": orientation_invariant_floor(selected),
            "full_template_reference": full_template_reference(len(selected)),
            "strategies": {name: metrics(selected, name) for name in (*PROVIDERS, *RULES)},
            "by_seat": {
                seat: {name: metrics([row for row in selected if row["seat"] == seat], name)
                       for name in (*PROVIDERS, *RULES)}
                for seat in ACTIONS
            },
            "comparisons": {
                f"{left}_minus_{right}": {
                    endpoint: paired_summary(selected, left, right, endpoint)
                    for endpoint in ("accuracy", "net_utility")
                }
                for left, right in (("qwen", "deepseek"),
                                    ("qwen", "always_wait"), ("deepseek", "always_wait"),
                                    ("qwen", "independent_marginals"),
                                    ("deepseek", "independent_marginals"))
            },
        }
        for provider in PROVIDERS:
            audited = verification["models"][provider]["strata"][stratum]
            assert groups[stratum]["strategies"][provider]["exact_corners"] == audited["correct_corners"]
            assert abs(groups[stratum]["strategies"][provider]["mean_utility_loss"]
                       - audited["mean_regret_observed"]) < 1e-12
            assert (groups[stratum]["strategies"][provider]["mean_signed_interaction"]
                    == audited["mean_signed_interaction_complete"])
    result = {
        "source_sha256": {name: sha256((SOURCE / name).read_bytes()).hexdigest()
                          for name in ("cases.jsonl", "requests.jsonl", "records.jsonl", "lock.json")},
        "bootstrap": {"draws": DRAWS, "seed": SEED, "resample_unit": "whole template within seat and panel"},
        "larger_template_bank_illustrations": [full_template_reference(n) for n in (16, 24, 32, 48, 64)],
        "groups": groups,
        "templates": rows,
    }
    (HERE / "results.json").write_bytes((json.dumps(result, indent=2, sort_keys=True) + "\n").encode())


if __name__ == "__main__":
    main()
