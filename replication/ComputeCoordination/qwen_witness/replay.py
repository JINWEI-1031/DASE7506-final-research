"""Replay a single recorded-Qwen contract with four packet-delivery schedules."""

import argparse
import csv
import hashlib
import json
from collections import defaultdict, deque
from pathlib import Path

from engine.cache_audit import VersionPushRun
from engine.language import Parser, decode, request_key
from engine.scoring import independent_score, offline_bound
from engine.simulation import Budget, Case, Notice


HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
ARMS = (
    ("baseline", None, 0, 10, True, 44),
    ("direct_reply_plus_3", "direct_reply", 3, 10, True, 44),
    ("transfer_order_plus_2", "transfer_order", 2, 12, True, 44),
    ("transfer_order_plus_3", "transfer_order", 3, 13, False, 0),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def json_bytes(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def check_freeze():
    freeze = json.loads((HERE / "freeze.json").read_bytes())
    for name, expected in freeze["bundled_files_sha256_normalized_lf"].items():
        source = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
        require(hashlib.sha256(source).hexdigest() == expected, f"Freeze mismatch for {name}")
    return freeze


def load_inputs(freeze):
    with (FIXTURES / "baseline_metrics.csv").open(encoding="utf-8", newline="") as stream:
        baseline_metrics, = csv.DictReader(stream)
    saved = json.loads((FIXTURES / "baseline_trace.json").read_bytes())
    for key in ("case", "backend", "regime", "policy"):
        require(saved[key] == baseline_metrics[key] == freeze[key], f"Fixture disagrees on {key}")
    record = json.loads((FIXTURES / "case.json").read_bytes())
    starts = tuple(record["starts"])
    cap = record["cap"]
    notices = []
    for notice in record.pop("notices"):
        truth = decode(notice.pop("truth"), len(starts), cap)
        notices.append(Notice(**notice, truth=truth))
    require(record["name"] == saved["case"], "Truth notices belong to a different case")
    for key in ("starts", "initial_owners", "costs"):
        record[key] = tuple(record[key])
    case = Case(**record, notices=tuple(notices))
    parser = Parser("replay", replay=FIXTURES / "capture.jsonl")
    keys = {request_key(n.text, len(starts)) for n in notices}
    require(parser.records.keys() == keys, "Capture rows do not match the four frozen notices")
    for notice in notices:
        capture = parser.records[request_key(notice.text, len(starts))]
        require(capture["model"] == freeze["capture_model"]["name"] and capture["notice"] == notice.text,
                "Wrong capture model or prompt")
        require(parser.parse(notice.text, len(starts), cap).quote == notice.truth,
                "Captured quote does not match this witness's true notice")
    return case, parser, saved, baseline_metrics


class DeliveryProbe(VersionPushRun):
    """Requeue just the exact original packet, after the real send has succeeded."""

    def __init__(self, case, policy, parser, budget, packet, extra_ticks):
        super().__init__(case, policy, parser, budget)
        self.packet = packet
        self.extra_ticks = extra_ticks
        self.interventions = 0

    def send(self, sender, receiver, kind, payload, action):
        sent = super().send(sender, receiver, kind, payload, action)
        if sent and self.packet is not None:
            if json.loads(json.dumps(self.trace[-1])) == self.packet:
                require(self.interventions == 0, "Matched more than one delivery")
                original = self.now + self.case.latency
                delivery = self.arrivals[original].pop()
                require(delivery[:3] == (kind, sender, receiver), "Send did not queue its matched delivery")
                self.arrivals[original + self.extra_ticks].append(delivery)
                self.interventions += 1
        return sent


def channel(event):
    return tuple(event[key] for key in ("kind", "sender", "receiver"))


def check_deliveries(events, latency, delayed_packet, delay):
    """Match wire sends and receives, then return the observed order delivery tick."""
    pending = defaultdict(deque)
    changed = 0
    order_arrival = None
    for event in events:
        kind = event["event"]
        if kind == "send":
            pending[channel(event)].append(event)
        elif kind == "receive":
            queue = pending[channel(event)]
            require(queue, "Receive has no matching send")
            sent = queue.popleft()
            extra = delay if sent == delayed_packet else 0
            changed += bool(extra)
            require(event["tick"] == sent["tick"] + latency + extra, "Unexpected transport timing")
            if event["kind"] == "transfer_order":
                require(order_arrival is None, "More than one transfer order arrived")
                order_arrival = event["tick"]
    require(changed == bool(delay) and not any(pending.values()), "Missing or surplus delivery changes")
    require(order_arrival is not None, "Transfer order arrival omitted")
    return order_arrival


def baseline_sends(events):
    return [e for e in events if e["event"] == "send" and e["kind"] != "receipt"]


def run_arm(case, parser, saved, spec):
    name, packet_kind, delay, expected_arrival, expected_acceptance, expected_net = spec
    original_packets = baseline_sends(saved["events"])
    packet = None
    if packet_kind:
        packet, = (event for event in original_packets if event["kind"] == packet_kind)

    budget = Budget(**saved["budgets"])
    engine = DeliveryProbe(case, saved["policy"], parser, budget, packet, delay)
    actual = engine.run()
    events = json.loads(json.dumps(engine.trace))
    require(engine.interventions == bool(delay), f"{name}: wrong number of intervened deliveries")
    require(baseline_sends(events) == original_packets, f"{name}: original packet sends differ")
    order_arrival = check_deliveries(events, case.latency, packet, delay)
    commit, = (event for event in events if event["event"] == "commit")
    receipt, = (event for event in events if event["event"] == "send" and event["kind"] == "receipt")
    require(receipt["tick"] == commit["tick"] and receipt["payload"] == {"accepted": commit["accepted"]},
            f"{name}: ledger receipt disagrees with decision")
    independent = independent_score(case, events, budget, order_delivery=lambda _: order_arrival)
    gross = sum(actual.utility.values())
    observed = (gross, actual.move_cost, gross - actual.move_cost, "".join(actual.assignments),
                actual.moves, actual.idle, engine.rejected, engine.messages, engine.bytes)
    score_keys = ("gross_value", "handoff_cost", "net_value", "assignment", "moves", "idle_slots",
                  "rejected_transfers", "messages", "bytes")
    require(observed == tuple(independent[key] for key in score_keys), f"{name}: independent score disagrees")
    require((order_arrival, commit["accepted"], independent["net_value"])
            == (expected_arrival, expected_acceptance, expected_net), f"{name}: witness result differs")
    return {
        "arm": name,
        "delayed_packet": packet,
        "extra_delivery_ticks": delay,
        "order_arrival_tick": order_arrival,
        "commit_accepted": commit["accepted"],
        "receipted_order": receipt["payload"],
        "first_ordered_slot_start_tick": min(case.starts[slot] for slot in commit["slots"]),
        **{key: independent[key] for key in score_keys},
        "locked_attempts": independent["locked_attempts"],
        "locked_moves": independent["locked_moves"],
        "cache_hits": engine.cache_hits,
        "events": events,
    }


def check_baseline(case, saved, expected_metrics, baseline):
    require(baseline["events"] == saved["events"], "Baseline event-for-event replay differs from the saved trace")
    score = independent_score(case, baseline["events"], Budget(**saved["budgets"]))
    del score["wire_by_party"]
    bound = offline_bound(case)
    score.update({
        "offline_upper_bound": bound,
        "offline_gap": bound - score["net_value"],
        "net_less_all_communication_cost": score["net_value"] - score["cost_with_public_notices"],
        "gain_over_initial_allocation": score["net_value"] - score["baseline_A"] - score["baseline_B"],
        "transfer_orders": sum(e["kind"] == "transfer_order" for e in baseline_sends(baseline["events"])),
        "accepted_orders": int(baseline["commit_accepted"]),
        "cache_pushes": sum(e["kind"] == "cache_push" for e in baseline_sends(baseline["events"])),
        "gate_skips": sum(e["event"] == "gate_skip" for e in baseline["events"]),
        "budget_blocks": sum(e["event"] == "budget_block" for e in baseline["events"]),
        "cache_hits": baseline["cache_hits"],
    })
    actual = {key: saved[key] for key in ("split", "backend", "case", "family", "regime", "policy")}
    actual.update({key: str(value) for key, value in score.items()})
    require(actual == expected_metrics, "Baseline score differs from the saved CSV row")


def replay():
    freeze = check_freeze()
    case, parser, saved, expected_metrics = load_inputs(freeze)
    arms = [run_arm(case, parser, saved, spec) for spec in ARMS]
    check_baseline(case, saved, expected_metrics, arms[0])
    return {
        "scope": freeze["scope"],
        "time_unit": "simulated event tick",
        "trace_line_one_based": freeze["fixture_lines_one_based"]["traces"],
        "case": case.name,
        "backend": freeze["capture_model"]["name"],
        "regime": saved["regime"],
        "policy": saved["policy"],
        "slot_starts": case.starts,
        "baseline_matches_original_trace_and_metrics": True,
        "arms": arms,
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="Destination for the deterministic replay JSON")
    args = cli.parse_args()
    args.out.write_bytes(json_bytes(replay()))


if __name__ == "__main__":
    main()
