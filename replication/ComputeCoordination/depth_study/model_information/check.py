"""Check pairing, non-leakage, and reward with formulas independent of the scheduler."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CELL_ORDER = tuple(product(range(2), repeat=2))


def load_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def arm_utility(snapshot, delay, authorization, action):
    _, deadline, notice = authorization
    arrival = snapshot["fallback_arrival"]
    packets, payload = 3, 208
    if action == "push":
        packets, payload = packets + 1, payload + 120
    if action == "ask":
        packets, payload = packets + 2, payload + 160
    if action != "wait":
        arrival = min(arrival, delay)
    if snapshot["receiver_has_current_quote"]:
        arrival = 0
    work_done = max(arrival, notice) + snapshot["work_ticks"]
    net = snapshot["gross_value"] - snapshot["exercise_cost"]
    commits = net > 0 and work_done <= min(deadline, snapshot["horizon"])
    return (net if commits else 0) - 0.35 * (packets + commits) - 0.001 * (payload + 64 * commits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    cases = load_jsonl(ROOT / "cases.jsonl")
    requests = load_jsonl(ROOT / "requests.jsonl")
    request_keys = {req["request_hash"] for req in requests}
    assert len(cases) == 56 and len(requests) == len(request_keys) == 224
    assert len({case["seed"] for case in cases}) == len(cases)
    bodies = {req["case"]: req["body"] for req in requests}
    for req in requests:
        assert sha256(canonical(req["body"])).hexdigest() == req["request_hash"]
        assert req["body"]["model"] == "deepseek-flash"
        assert req["body"]["temperature"] == 0
        assert req["body"]["thinking"] == {"type": "disabled"}
    scored_path = args.results / "templates.jsonl"
    scored = {row["case"]: row for row in load_jsonl(scored_path)} if scored_path.is_file() else {}
    profiles, certificates = Counter(), Counter()
    world_early = Counter()
    for case in cases:
        case_id = case["case"]
        snapshot = case["snapshot"]
        legal = set(snapshot["legal_actions"])
        early = (legal - {"wait"}).pop()
        delays, auth = case["delays"], case["authorization"]
        profiles[case["seat"], case["profile"]] += 1
        modes = {mode: json.loads(bodies[f"{case_id}-{mode}"]["messages"][1]["content"])
                 for mode in ("marginal", "reference", "joint_a", "joint_b")}
        base = modes["marginal"]
        assert base.keys() == snapshot.keys() | {"marginal_immediate_delay", "marginal_authorization"}
        assert base | snapshot == base
        assert sorted(base["marginal_immediate_delay"]) == sorted(delays)
        assert sorted(base["marginal_authorization"]) == sorted(auth)
        expected = {}
        previous_rows = None
        for mode in ("reference", "joint_a", "joint_b"):
            observation = modes[mode]
            assert observation.keys() == base.keys() | {"forecast_table"}
            assert all(observation[key] == value for key, value in base.items())
            table = observation["forecast_table"]
            assert table["type"] == ("product reference" if mode == "reference" else "calibrated paired forecast")
            count_dict = {(delay, tuple(window)): weight for delay, window, weight in table["rows"]}
            assert len(count_dict) == 4 and min(count_dict.values()) > 0
            assert all(sum(v for (d, _), v in count_dict.items() if d == delay) == 8 for delay in delays)
            assert all(sum(v for (_, a), v in count_dict.items() if a == tuple(window)) == 8 for window in auth)
            current_rows = [(delay, window) for delay, window, _ in table["rows"]]
            assert previous_rows is None or current_rows == previous_rows
            previous_rows = current_rows
            expected[mode] = {
                action: sum(weight * arm_utility(snapshot, delay, window, action)
                            for (delay, window), weight in count_dict.items()) / 16 for action in legal
            }
        for action in legal:
            average = (expected["joint_a"][action] + expected["joint_b"][action]) / 2
            assert math.isclose(average, expected["reference"][action], abs_tol=1e-10)
        choices = tuple(early if expected[mode][early] > expected[mode]["wait"] else "wait"
                        for mode in ("joint_a", "joint_b"))
        if case["profile"] == "switch":
            assert set(choices) == legal
            world_early[case["seat"], choices.index(early)] += 1
        elif case["profile"] == "wait_control":
            assert choices == ("wait", "wait")
        else:
            assert choices == (early, early)
        gains = [arm_utility(snapshot, delays[i], auth[j], early) -
                 arm_utility(snapshot, delays[i], auth[j], "wait") for i, j in CELL_ORDER]
        bounds = sorted(((gains[0] + gains[3]) / 2, (gains[1] + gains[2]) / 2))
        cert = early if bounds[0] > 1e-9 else "wait" if bounds[1] < -1e-9 else None
        certificates[cert or "ambiguous"] += 1
        if scored:
            row = scored[case_id]
            assert row["certificate"] == cert
            assert all(math.isclose(a, b, abs_tol=1e-10) for a, b in zip(row["certificate_bounds"], bounds))
            for mode in ("joint_a", "joint_b"):
                for action in legal:
                    assert math.isclose(row["world_scores"][mode][action], expected[mode][action], abs_tol=1e-10)
            for mode, arm in row["modes"].items():
                assert set(arm["actions"].values()) <= legal
                if mode != "joint":
                    assert arm["actions"]["joint_a"] == arm["actions"]["joint_b"]
                got = sum(expected[world][action] for world, action in arm["actions"].items()) / 2
                assert math.isclose(got, arm["expected_utility"], abs_tol=1e-10)
    assert certificates == {"ambiguous": 40, "wait": 8, "ask": 4, "push": 4}
    for seat in ("receiver", "owner"):
        assert profiles[seat, "switch"] == 20
        assert profiles[seat, "wait_control"] == profiles[seat, "early_control"] == 4
        assert world_early[seat, 0] == world_early[seat, 1] == 10
    print(f"Verified 56 paired templates and 224 request bodies; checked {len(scored)} scored records.")


if __name__ == "__main__":
    main()
