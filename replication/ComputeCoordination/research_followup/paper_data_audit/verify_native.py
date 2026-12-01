"""Independently rescore the native outcome contrasts with Python's standard library."""

from collections import Counter
import gzip
import hashlib
import json
from math import comb, isclose
from pathlib import Path


NATIVE = Path(__file__).resolve().parents[1] / "native"


def binomial_upper_tail(n, k, p):
    return sum(comb(n, j) * p**j * (1 - p)**(n - j) for j in range(k, n + 1))


def invert_binomial_upper_tail(n, k, probability):
    low, high = 0.0, 1.0
    for _ in range(60):
        p = (low + high) / 2
        if binomial_upper_tail(n, k, p) < probability:
            low = p
        else:
            high = p
    return (low + high) / 2


def bounds(k, n):
    low = 0.0 if not k else invert_binomial_upper_tail(n, k, 0.0125)
    high = 1.0 if k == n else invert_binomial_upper_tail(n, k + 1, 0.9875)
    return low, high


def compare(values):
    first, second = zip(*values)
    n = len(values)
    differences = Counter(a - b for a, b in values)
    favored, harmed = differences[1], differences[-1]
    lower_good, upper_good = bounds(favored, n)
    lower_bad, upper_bad = bounds(harmed, n)
    discordant = favored + harmed
    symmetric_tail = sum(comb(discordant, i) for i in range(min(favored, harmed) + 1))
    return {"first": sum(first), "second": sum(second), "n": n, "first_only": favored,
            "second_only": harmed, "difference": (favored - harmed) / n,
            "ci95": [lower_good - upper_bad, upper_good - lower_bad],
            "exact_p": min(1, 2 * symmetric_tail / 2**discordant)}


def decode():
    source = NATIVE / "recorded" / "frames.jsonl.gz"
    completion = json.loads((source.parent / "completion.json").read_bytes())
    raw = source.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == completion["raw_sha256"]
    trials = {}
    for line in gzip.decompress(raw).splitlines():
        record = json.loads(line)
        frame = record["frame"]
        key = (frame["block"], record["load"], frame["arm"])
        assert key not in trials
        jobs = {job["job"]: job for job in frame["results"]}
        assert len(frame["results"]) == 2 and set(jobs) == {"target", "owner"}
        target = jobs["target"]["ledger_done_ns"] < frame["deadline_ns"]
        owner = jobs["owner"]["check_ns"] < frame["owner_deadline_ns"]
        assert jobs["target"]["status"] == ("committed" if target else "expired")
        assert jobs["owner"]["status"] == ("owner_on_time" if owner else "owner_late")
        offers = {event["type"]: event for event in frame["offers_and_notices"] if event["type"].startswith("offer")}
        assert offers["offer_fallback"]["actionable"] == 1
        if frame["arm"] != "late":
            assert offers["offer_early"]["actionable"] == (frame["arm"] == "early")
        trials[key] = {"target": target, "owner": owner, "both": target and owner,
                       "offer_bytes": sum(offer["frame_bytes"] for offer in offers.values())}
    return trials


def main():
    archived = json.loads((NATIVE / "results" / "summary.json").read_bytes())
    trials = decode()
    blocks = list(range(archived["blocks"]))
    paired = {}
    for load in ("quiet", "competing"):
        pairs = [(trials[block, load, "early"], trials[block, load, "sham"]) for block in blocks]
        assert all(a["offer_bytes"] == b["offer_bytes"] == 263 for a, b in pairs)
        paired[load] = {}
        for endpoint in ("target", "owner", "both"):
            result = compare([(a[endpoint], b[endpoint]) for a, b in pairs])
            expected = archived["paired"][load]["sham"][endpoint]
            for field in result:
                got = result[field] if field == "ci95" else [result[field]]
                want = expected[field] if field == "ci95" else [expected[field]]
                assert all(isclose(a, b, abs_tol=1e-12, rel_tol=0) for a, b in zip(got, want))
            paired[load][endpoint] = result
    assert len(trials) == len(blocks) * 6
    print(json.dumps({"blocks": len(blocks), "trials": len(trials),
                      "offer_bytes_by_early_or_sham_trial": 263, "paired": paired}, indent=2))


if __name__ == "__main__":
    main()
