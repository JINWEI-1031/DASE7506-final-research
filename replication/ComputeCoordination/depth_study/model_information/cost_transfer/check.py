"""Independently verify the tariff treatment and monetary thresholds."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRICES = (0.10, 0.55, 1.40)
PROFILES = {
    "low_cross": (True, False, False), "high_cross": (True, True, False),
    "always_early": (True, True, True), "always_wait": (False, False, False),
}


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def monetary_advantage(observation, price):
    def completes(arrival, authorization):
        _, end, notice = authorization
        return max(arrival, notice) + observation["work_ticks"] <= min(end, observation["horizon"])

    fallback = observation["fallback_arrival"]
    rows = observation["forecast_table"]["rows"]
    denominator = sum(count for _, _, count in rows)
    rescues = sum(count for delay, auth, count in rows
                  if completes(min(delay, fallback), auth) and not completes(fallback, auth))
    net = observation["gross_value"] - observation["exercise_cost"]
    owner = observation["seat"] == "owner"
    return rescues / denominator * (net - price - .064) - (price + .120 if owner else 2 * price + .160)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    cases = read_jsonl(ROOT / "cases.jsonl")
    requests = {r["case"]: r["body"] for r in read_jsonl(ROOT / "requests.jsonl")}
    scored_path = args.results / "templates.jsonl"
    scored = {row["case"]: row for row in read_jsonl(scored_path)} if scored_path.exists() else {}
    assert len(cases) == len({case["seed"] for case in cases}) == 24 and len(requests) == 72
    strata = Counter((case["seat"], case["profile"]) for case in cases)
    assert len(strata) == 8 and set(strata.values()) == {3}
    price_actions = defaultdict(set)
    for case in cases:
        msgs = [requests[f"{case['case']}-{i}"]["messages"] for i in range(3)]
        assert msgs[0][0] == msgs[1][0] == msgs[2][0]
        observations = [json.loads(item[1]["content"]) for item in msgs]
        assert tuple(obs.pop("packet_price") for obs in observations) == PRICES
        assert observations[0] == observations[1] == observations[2]
        base = observations[0]
        assert set(base) == set(case["snapshot"]) | {
            "marginal_immediate_delay", "marginal_authorization", "forecast_table"
        }
        assert not base["receiver_has_current_quote"]
        assert base["gross_value"] > base["exercise_cost"]
        gains = [monetary_advantage(base, price) for price in PRICES]
        assert min(abs(gain) for gain in gains) >= .08 - 1e-10
        early_pattern = tuple(gain > 0 for gain in gains)
        assert early_pattern == PROFILES[case["profile"]]
        for index, move in enumerate(early_pattern):
            price_actions[case["seat"], index].add(move)
        early = "push" if base["seat"] == "owner" else "ask"
        if scored:
            row = scored[case["case"]]
            assert row["choices"]["exact"] == [early if flag else "wait" for flag in early_pattern]
            for idx, action in enumerate(row["choices"]["deepseek"]):
                expected_regret = 0 if action == row["choices"]["exact"][idx] else abs(gains[idx])
                assert abs(expected_regret - (row["scores"]["exact"][idx] - row["scores"]["deepseek"][idx])) < 1e-10
    assert all(value == {False, True} for value in price_actions.values())
    print(f"Verified price-only treatment and thresholds for 24 templates, and {len(scored)} scored records.")


if __name__ == "__main__":
    main()
