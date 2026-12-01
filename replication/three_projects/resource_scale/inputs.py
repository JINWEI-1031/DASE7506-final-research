"""Freeze the previous experiment's exact 39 requests before inference."""

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESOURCE = HERE.parent / "resource"
LANGUAGE_CPU = HERE.parent / "language_cpu"
REQUESTS = HERE / "requests.jsonl"
FREEZE = HERE / "freeze.json"
HOLDOUT = RESOURCE / "data" / "holdout.jsonl"
BASELINE = RESOURCE / "data" / "qwen25_05b_cpu_replay.jsonl"

sys.path.insert(0, str(RESOURCE))
sys.path.insert(0, str(LANGUAGE_CPU))
from qwen_capture import GRAMMAR
from language import SYSTEM, request_key
from run import read_cases, require_freeze, sha
from scenarios import cases


def datasets():
    require_freeze(RESOURCE / "data" / "freeze.json", HOLDOUT)
    return {"dev": tuple(cases("dev")), "holdout": tuple(read_cases(HOLDOUT))}


def jsonl(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def request_rows():
    seen = {}
    for split, contracts in datasets().items():
        for contract in contracts:
            for notice in contract.notices:
                slots = len(contract.starts)
                if slots != 4:
                    raise ValueError("Frozen extraction grammar requires exactly four slots")
                key = request_key(notice.text, slots)
                if key not in seen:
                    seen[key] = {
                        "request_sha256": key, "split_first_seen": split, "notice": notice.text,
                        "user": f"Slots in order: s1 to s{slots}.\n{notice.text}",
                    }
    old_rows = jsonl(BASELINE)
    old = {r["request_sha256"]: (r["split_first_seen"], r["notice"]) for r in old_rows}
    if len(old_rows) != 39 or old != {k: (v["split_first_seen"], v["notice"]) for k, v in seen.items()}:
        raise ValueError("Frozen requests differ from the previous 0.5B capture")
    return list(seen.values())


def sources():
    files = (
        HOLDOUT, BASELINE, RESOURCE / "data" / "freeze.json", RESOURCE / "cache_audit.py",
        RESOURCE / "qwen_capture.py", LANGUAGE_CPU / "runtime.py", LANGUAGE_CPU / "runtime-lock.json",
    )
    return {p.relative_to(HERE.parent).as_posix(): sha(p) for p in files}


def protocol():
    data = {"system": SYSTEM, "grammar": GRAMMAR, "temperature": 0, "seed": 7506,
            "max_tokens": 100, "cache_prompt": False}
    return {"decode": data, "sources_sha256_normalized_lf": sources()}


def freeze():
    rows = request_rows()
    with REQUESTS.open("x", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    record = {
        "requests_sha256": hashlib.sha256(REQUESTS.read_bytes()).hexdigest(),
        "unique_requests": {split: sum(row["split_first_seen"] == split for row in rows)
                            for split in ("dev", "holdout")},
        **protocol(),
    }
    with FREEZE.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def load_frozen(*, check_scoring_sources=False):
    record = json.loads(FREEZE.read_text(encoding="utf-8"))
    if hashlib.sha256(REQUESTS.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != record["requests_sha256"]:
        raise ValueError("Request file differs from the freeze")
    if check_scoring_sources and any(record[key] != value for key, value in protocol().items()):
        raise ValueError("Experiment source files or decode settings differ from the freeze")
    return record, jsonl(REQUESTS)


if __name__ == "__main__":
    print(json.dumps(freeze(), ensure_ascii=False, indent=2))
