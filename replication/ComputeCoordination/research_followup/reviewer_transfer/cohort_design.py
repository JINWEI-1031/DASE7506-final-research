"""Construct a frozen held-out bank and optional direct-action requests."""

from datetime import datetime, timezone
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from random import Random
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "blinded_models"))
from design import PROVIDERS

SEEDS = tuple(range(7506032100, 7506032156))
KINDS = ("opening", "horizon", "fallback", "duration", "revision", "tariff", "split")
LIVE_INDICES = (0, 9, 16, 25, 32, 41, 48, 49)
ACTIONS = {"receiver": "ask", "owner": "push"}
PACKETS = {"receiver": (2, 160), "owner": (1, 120)}
SYSTEM = """Choose the legal tick-0 communication action with maximum expected net utility. Return one JSON object with just the key action and a legal action value.

Waiting sends no extra immediate packets. Asking sends an extra query and quote, pushing sends an extra quote. The scheduled fallback query and quote run regardless. Quotes contain the current version when sent, at tick 0 for the immediate quote and at fallback_query_tick for the fallback. At the stated revision tick, if any, the version changes before any other events that tick. Previously cached quotes are invalidated and older arriving quotes are rejected.

Forecast rows are exclusive possible futures. Each row lists [immediate quote arrival, fallback quote arrival], authorization [open tick, last valid commit tick, notice receipt tick] or null, revision tick or null, and frequency count. Divide each count by the sum of all counts. The notice may arrive before opening. No quote is cached at entry. Work can start with a current quote, at or after authorization opening and receipt, only once per version. It takes work_ticks. To commit one must finish at or before both window closing and the public horizon, still on the same version, with gross value above exercise cost.

A commit earns gross value minus exercise cost; otherwise there are no earnings. A query, quote and commit are 40, 120 and 64 bytes. Each packet costs packet_price plus byte_price per byte. The choices incur identical costs for scheduled fallback, authorization and revision, even when a commit occurs. Use the joint frequencies before the forecast row is realized."""


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(data):
    return sha256(data).hexdigest()


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def write_rows(path, records):
    path.write_bytes(b"".join(encode(record) + b"\n" for record in records))


def make_template(index, seed):
    rng = Random(seed)
    kind = KINDS[index // 8]
    seat = tuple(ACTIONS)[index % 2]
    packet_count, byte_count = PACKETS[seat]
    early = ACTIONS[seat]
    near = rng.randint(1, 5)
    cutoff = near + rng.randint(4, 7)
    far = cutoff + rng.randint(2, 6)
    late = cutoff + rng.randint(1, 4)
    fallback_query = near + 1
    quick = cutoff - rng.randint(1, 2)
    work = rng.randint(2, 6)
    last = cutoff + work
    extended = max(far, late) + work + rng.randint(3, 6)
    raw_gain, exercise = rng.randint(7, 17), rng.randint(0, 7)
    column_total = rng.randint(7, 13)
    low = rng.randint(1, 2)
    high = column_total - low
    total = column_total * 8
    split = kind == "split"
    switch = rng.randrange(2)
    max_rescue = high * (2 if split else 1)
    threshold = column_total if split else column_total / 2
    price = (threshold * (raw_gain * 1000 - 64) - total * byte_count) / (total * packet_count + threshold)
    high_price = ((max_rescue + 2) * (raw_gain * 1000 - 64) - total * byte_count) / (total * packet_count + max_rescue + 2)
    coordinates = rng.sample(list(product(range(2), range(4))), 8)
    legal = rng.sample(["wait", early], 2)
    notices = rng.sample(range(cutoff), 4)
    opens = [rng.randint(0, notice) for notice in notices]
    cutoff_branch = [opens[0], last, cutoff]
    impossible_branch = [opens[1], last, cutoff + 1]
    spacious_branch = [opens[2], extended, rng.randint(0, near)]
    control_branch = None if rng.randrange(2) else [opens[3], last, last]
    revision_type = ("stale" if index % 4 < 2 else "in_flight") if kind == "revision" else None
    template = {"id": f"H{index + 1:02d}", "seed": seed, "kind": kind, "seat": seat,
                "revision_type": revision_type, "conditions": []}

    for physical, orientation in product(range(2), repeat=2):
        gate = physical ^ switch
        first = (high, low) if orientation == 0 else (low, high)
        top = [*first, *first] if split else [*first, low + 1, high - 1]
        masses = [top, [column_total - count for count in top]]
        timings = [[near, late], [far, quick]]
        windows = [cutoff_branch, impossible_branch, spacious_branch, control_branch]
        revisions = [None] * 4
        horizon = extended
        duration = work
        tariff = price
        if kind in {"opening", "split"}:
            early_columns = (0, 2) if gate == 0 else (1, 3)
            for column in range(4 if split else 2):
                opens_at = cutoff if column in early_columns else cutoff + 1
                windows[column] = [opens_at, last, notices[column]]
        elif kind == "horizon":
            horizon = last - gate
            windows[2] = [opens[2], extended, cutoff + 1]
        elif kind == "fallback":
            timings[0][1] = cutoff if gate else late
        elif kind == "duration":
            duration = work + gate
        elif kind == "revision":
            revisions[0] = (near if revision_type == "stale" else last - 1) if gate else None
        elif kind == "tariff":
            tariff = high_price if gate else price

        snapshot = {
            "seat": seat, "legal_actions": legal, "fallback_query_tick": fallback_query,
            "horizon": horizon, "work_ticks": duration, "gross_value": raw_gain + exercise,
            "exercise_cost": exercise, "packet_price": round(tariff) / 1000, "byte_price": 0.001,
            "forecast": [[timings[i], windows[j], revisions[j], masses[i][j]] for i, j in coordinates],
        }
        template["conditions"].append({"corner": f"{physical}{orientation}", "snapshot": snapshot})
    return template


def build():
    templates = [make_template(index, seed) for index, seed in enumerate(SEEDS)]
    requests = []
    for index in LIVE_INDICES:
        template = templates[index]
        for condition in template["conditions"]:
            for provider, settings in PROVIDERS.items():
                body = {
                    "model": settings["model"], **settings["thinking"], "temperature": 0,
                    "max_tokens": 96, "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": SYSTEM},
                                 {"role": "user", "content": encode(condition["snapshot"]).decode()}],
                }
                requests.append({"provider": provider, "contract": template["id"], "arm": condition["corner"],
                                 "request_sha256": digest(encode(body)), "body": body})
    Random(7506032160).shuffle(requests)
    return templates, requests


def check_contrasts(templates, requests):
    assert len(templates) == 56 and len(requests) == 64
    assert len({request["request_sha256"] for request in requests}) == 64
    signatures = set()
    for template in templates:
        corners = {record["corner"]: record["snapshot"] for record in template["conditions"]}
        for gate in ("0", "1"):
            first, second = (corners[gate + orientation] for orientation in ("0", "1"))
            assert {k: v for k, v in first.items() if k != "forecast"} == {k: v for k, v in second.items() if k != "forecast"}
            assert [row[:-1] for row in first["forecast"]] == [row[:-1] for row in second["forecast"]]
            for position in (0, 1):
                totals = []
                for snapshot in (first, second):
                    marginal = {}
                    for row in snapshot["forecast"]:
                        key = encode(row[0] if position == 0 else row[1:3])
                        marginal[key] = marginal.get(key, 0) + row[-1]
                    totals.append(marginal)
                assert totals[0] == totals[1]
        for snapshot in corners.values():
            key = encode(snapshot)
            assert key not in signatures
            signatures.add(key)


LOCKED = (
    "PROTOCOL.md", "cohort_design.py", "score.py", "collect_live.py",
    "templates.jsonl", "requests.jsonl", "../blinded_models/design.py",
    "../blinded_models/run.py", "../blinded_models/retry.py",
    "../../deepseek_experiment/simulator.py",
)


def freeze():
    lock_path = ROOT / "freeze.json"
    if lock_path.exists():
        raise SystemExit("A freeze already exists.")
    templates, requests = build()
    check_contrasts(templates, requests)
    write_rows(ROOT / "templates.jsonl", templates)
    write_rows(ROOT / "requests.jsonl", requests)
    manifest = {path: digest((ROOT / path).read_bytes().replace(b"\r\n", b"\n")) for path in LOCKED}
    lock = {"frozen_at_utc": datetime.now(timezone.utc).isoformat(), "sha256_lf": manifest}
    lock_path.write_bytes(json.dumps(lock, indent=2, sort_keys=True).encode() + b"\n")


def verify():
    lock = json.loads((ROOT / "freeze.json").read_bytes())
    if set(lock["sha256_lf"]) != set(LOCKED):
        raise SystemExit("The freeze manifest differs from the required file set.")
    for path, expected in lock["sha256_lf"].items():
        if digest((ROOT / path).read_bytes().replace(b"\r\n", b"\n")) != expected:
            raise SystemExit(f"Frozen source mismatch in {path}.")
    templates, requests = rows(ROOT / "templates.jsonl"), rows(ROOT / "requests.jsonl")
    if (templates, requests) != build():
        raise SystemExit("Generated inputs differ from the frozen bank.")
    check_contrasts(templates, requests)
    return templates, requests


if __name__ == "__main__":
    if sys.argv[1:] == ["--freeze"]:
        freeze()
    elif not sys.argv[1:]:
        templates, requests = verify()
        print(f"Verified {len(templates)} held-out templates and {len(requests)} live requests.")
    else:
        raise SystemExit("Use --freeze once, or no arguments to verify.")
