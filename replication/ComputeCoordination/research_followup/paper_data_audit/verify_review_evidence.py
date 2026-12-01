"""Check literal prompt cues, transfer timelines, and native deadline metrics offline."""

from collections import Counter
from fractions import Fraction
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys


FOLLOWUP = Path(__file__).resolve().parents[1]
TRANSFER = FOLLOWUP / "reviewer_transfer"
EARLY = {"receiver": "ask", "owner": "push"}
EARLY_TRAFFIC = {"ask": (2, 160), "push": (1, 120), "wait": (0, 0)}


def read_rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def metered_terms(snapshot, action):
    packet = Fraction(str(snapshot["packet_price"]))
    byte = Fraction(str(snapshot["byte_price"]))
    packets, size = EARLY_TRAFFIC[action]
    commit = snapshot["gross_value"] - snapshot["exercise_cost"] - packet - 64 * byte
    return commit, packets * packet + size * byte


def check_prompt_cue(cases_path, requests_path):
    requests = {}
    for row in read_rows(requests_path):
        body = row["body"]
        packed = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
        assert sha256(packed).hexdigest() == row["request_sha256"]
        key = row["contract"], row["arm"]
        messages = body["messages"]
        previous, providers = requests.setdefault(key, (messages, set()))
        assert messages == previous and row["provider"] not in providers
        providers.add(row["provider"])

    groups = {}
    for case in read_rows(cases_path):
        group = groups.setdefault(case["stratum"], Counter())
        for corner in case["conditions"]:
            messages, providers = requests.pop((case["contract"], corner["arm"]))
            assert providers == {"deepseek", "qwen"} and [m["role"] for m in messages] == ["system", "user"]
            snapshot = json.loads(messages[1]["content"])
            assert snapshot == corner["snapshot"]
            forecast = snapshot["forecast"]
            assert forecast["columns"] == ["immediate_arrival", "authorization", "count"]
            rows = forecast["rows"]
            total = sum(row[2] for row in rows)
            fast = min(row[0] for row in rows)
            earliest = min(row[1][2] for row in rows if row[1][2] > 0)
            (count,) = [n for arrival, window, n in rows if arrival == fast and window[2] == earliest]
            early = EARLY[snapshot["seat"]]
            commit, cost = metered_terms(snapshot, early)
            cue = early if Fraction(count, total) * commit > cost else "wait"

            def commits(quote, window):
                opening, closing, notice = window
                return max(quote, opening, notice) + snapshot["work_ticks"] <= min(closing, snapshot["horizon"])

            fallback = snapshot["fallback_arrival"]
            rescue = sum(n for arrival, window, n in rows
                         if commits(arrival, window) and not commits(fallback, window))
            delta = Fraction(rescue, total) * commit - cost
            exact = early if delta > 0 else "wait"
            assert delta == Fraction(corner["delta_20mills"], 20_000) and exact == corner["oracle"]
            if "cue" in corner:
                assert cue == corner["cue"]
            group.update(corners=1, priced_cue_correct=int(cue == exact),
                         count_above_four_correct=int((count > 4) == (exact == early)))
    assert not requests
    return groups


def check_notice_switches(primary):
    requests = {row["request_sha256"]: row for row in read_rows(primary / "requests.jsonl")}
    actions = {}
    for record in read_rows(primary / "records.jsonl"):
        request = requests[record["request_sha256"]]
        key = tuple(record[field] for field in ("provider", "contract", "arm"))
        assert key == tuple(request[field] for field in ("provider", "contract", "arm"))
        if record["status"] != "scorable":
            continue
        action = record["action"]
        snapshot = json.loads(request["body"]["messages"][1]["content"])
        assert key not in actions and action in snapshot["legal_actions"]
        assert record["http_status"] == 200 and record["finish_reason"] == "stop" and not record.get("refusal")
        assert json.loads(record["content"], object_pairs_hook=list) == [("action", action)]
        actions[key] = action
    assert len(actions) == len(requests) == 96

    cases = [case for case in read_rows(primary / "cases.jsonl") if case["stratum"] == "notice"]
    groups = {}
    for provider in ("deepseek", "qwen"):
        counts = Counter(pairs=0, observed_switches=0, switches_in_oracle_direction=0)
        for case in cases:
            corners = {condition["arm"]: condition for condition in case["conditions"]}
            for arms in (("00", "01"), ("10", "11")):
                left, right = (corners[arm]["snapshot"].copy() for arm in arms)
                left_rows = left.pop("forecast")["rows"]
                right_rows = right.pop("forecast")["rows"]
                assert left == right and left_rows != right_rows
                assert [row[:2] for row in left_rows] == [row[:2] for row in right_rows]
                expected = [corners[arm]["oracle"] for arm in arms]
                selected = [actions[provider, case["contract"], arm] for arm in arms]
                assert expected[0] != expected[1]
                counts.update(pairs=1, observed_switches=int(selected[0] != selected[1]),
                              switches_in_oracle_direction=int(selected == expected))
        assert counts["pairs"] == 16
        groups[provider] = counts
    return groups


def tick_finish(snapshot, row, action):
    """Run time forward directly from a public snapshot, with no event adapter."""
    arrivals, window, revision, _ = row
    if window is None or snapshot["gross_value"] <= snapshot["exercise_cost"]:
        return None
    opening, closing, notice = window
    quotes = [(snapshot["fallback_query_tick"], arrivals[1])]
    if action != "wait":
        quotes.append((0, arrivals[0]))
    current_version = 0
    cached = False
    scheduled_finishes = {}
    for tick in range(min(closing, snapshot["horizon"]) + 1):
        if tick == revision:
            current_version += 1
            cached = False
        for sent, arrived in quotes:
            if tick == arrived and int(revision is not None and sent >= revision) == current_version:
                cached = True
        if cached and tick >= notice and tick >= opening and current_version not in scheduled_finishes:
            scheduled_finishes[current_version] = tick + snapshot["work_ticks"]
        if scheduled_finishes.get(current_version) == tick:
            return tick
    return None


def check_transfer():
    sys.path.insert(0, str(TRANSFER))
    import reproduce
    import score
    from cohort_design import verify

    templates, _ = verify()
    reproduce.validate_opening_adapter()
    counts = Counter()
    for template in templates:
        for corner in template["conditions"]:
            snapshot = corner["snapshot"]
            early = EARLY[snapshot["seat"]]
            rescue, frequency = 0, 0
            for row in snapshot["forecast"]:
                _, window, revision, weight = row
                finished = []
                for action in ("wait", early):
                    finish = tick_finish(snapshot, row, action)
                    saved = score.run_branch(snapshot, row, "skip" if action == "wait" else action)
                    reference = score.finish(snapshot, row, action != "wait")
                    assert saved["finished"] == finish and reference == (finish is not None)
                    extra_packets, extra_bytes = EARLY_TRAFFIC[action]
                    notices = int(window is not None) + int(revision is not None)
                    commits = int(finish is not None)
                    assert saved["gain"] == commits * (snapshot["gross_value"] - snapshot["exercise_cost"])
                    assert saved["total_packets"] == 2 + notices + extra_packets + commits
                    assert saved["bytes"] == 160 + 48 * notices + extra_bytes + 64 * commits
                    finished.append(commits)
                    counts["action_paths"] += 1
                rescue += weight * (finished[1] - finished[0])
                frequency += weight
                counts["forecast_rows"] += 1
            commit, cost = metered_terms(snapshot, early)
            delta = Fraction(rescue, frequency) * commit - cost
            oracle = score.assess(template, corner)
            assert float(delta) == oracle["delta"] and (delta > 0) == oracle["choices"]["exact_rescue"]
            counts["decision_cases"] += 1
    assert counts == {"forecast_rows": 1792, "action_paths": 3584, "decision_cases": 224}
    return counts


def check_native_worker_end():
    recording = FOLLOWUP / "native" / "recorded"
    frames = (recording / "frames.jsonl.gz").read_bytes()
    completion = json.loads((recording / "completion.json").read_bytes())
    assert sha256(frames).hexdigest() == completion["raw_sha256"]
    groups = {}
    seen = set()
    for line in gzip.decompress(frames).splitlines():
        row = json.loads(line)
        frame = row["frame"]
        key = row["load"], frame["arm"]
        trial = frame["block"], *key
        assert trial not in seen
        seen.add(trial)
        group = groups.setdefault("/".join(key), Counter())
        group["trials"] += 1
        for job in frame["results"]:
            target = job["job"] == "target"
            deadline = frame["deadline_ns" if target else "owner_deadline_ns"]
            recorded_endpoint = job["ledger_done_ns" if target else "check_ns"]
            assert job["work_end_ns"] <= recorded_endpoint
            name = job["job"]
            group[f"{name}_worker_end_on_time"] += job["work_end_ns"] < deadline
            group[f"{name}_recorded_endpoint_on_time"] += recorded_endpoint < deadline
    assert len(groups) == 6 and len(seen) == 288 and all(group["trials"] == 48 for group in groups.values())
    return groups


def main():
    primary = FOLLOWUP / "blinded_models"
    stress = primary / "stress"
    print(json.dumps({
        "primary_cue": check_prompt_cue(primary / "cases.jsonl", primary / "requests.jsonl"),
        "stress_cue": check_prompt_cue(stress / "stress_cases.jsonl", stress / "stress_requests.jsonl"),
        "primary_notice_pair_switches": check_notice_switches(primary),
        "transfer_tick_replay": check_transfer(),
        "native_worker_end_vs_recorded_endpoint": check_native_worker_end(),
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
