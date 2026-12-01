"""Decode a locked three-request sample on a freshly started CPU server."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCALE = HERE.parent / "resource_scale"
sys.path.insert(0, str(SCALE))
from capture import traced_server
from inputs import jsonl, load_frozen


def config(model, results):
    scale_lock = SCALE / "runtime-lock.json"
    pinned_server = json.loads(scale_lock.read_text(encoding="utf-8"))["server"]
    server = SCALE / pinned_server["executable"]
    if model == "1.5b":
        replay = SCALE / "results" / "qwen25_15b_cpu_replay.jsonl"
        return replay, scale_lock, None, server
    weights = json.loads((HERE / "weights.json").read_text(encoding="utf-8"))
    lock_path = results / "local-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    first = weights["shards"][0]
    if (lock["model"]["name"], lock["model"]["sha256"]) != (weights["model"], first["sha256"]):
        raise ValueError("7B runtime lock differs from the weight manifest")
    if lock["server"]["executable_sha256"] != pinned_server["executable_sha256"]:
        raise ValueError("7B server digest differs from the scale study lock")
    for shard in weights["shards"]:
        with (HERE / "models" / shard["filename"]).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != shard["sha256"]:
                raise ValueError(f"Weight digest mismatch for {shard['filename']}")
    return results / "predictions.jsonl", lock_path, HERE / "models" / first["filename"], server


def recheck(model, results, out, port, sample_lock, freeze, rows):
    replay, lock_path, model_path, server_path = config(model, results)
    captured = jsonl(replay)
    original = {row["request_sha256"]: row for row in captured}
    if len(captured) != len(original) or set(original) != {row["request_sha256"] for row in rows}:
        raise ValueError(f"Incomplete original capture: {replay}")
    by_sha = {row["request_sha256"]: row for row in rows}
    fields = sample_lock["match_fields"]
    records = []
    decode = freeze["decode"]
    with traced_server(lock_path, out / f"{model}.server.log", port, 2, model_path,
                       server_path) as (client, pid, runtime_lock):
        alias = runtime_lock["model"]["name"]
        advertised = [item["id"] for item in client.request("/v1/models")["data"]]
        if advertised != [alias]:
            raise ValueError(f"Unexpected running model IDs: {advertised}")
        request = client.request
        replies = []

        def observed_request(*args, **kwargs):
            response = request(*args, **kwargs)
            replies.append(response)
            return response

        client.request = observed_request
        for sha in sample_lock["selected_request_sha256"]:
            expected = {field: original[sha][field] for field in fields}
            item = by_sha[sha]
            new = client.chat(decode["system"], item["user"], decode["max_tokens"],
                              decode["grammar"], cache_prompt=decode["cache_prompt"])
            actual = {field: new[field] for field in fields}
            actual["model"] = replies[-1]["model"]
            matching = {field: expected[field] == actual[field] for field in fields}
            records.append({"request_sha256": sha, "original": expected, "recheck": actual,
                            "match": matching})
            print(f"{model} {sha[:12]} {matching}", flush=True)
    payload = {"sample_lock": sample_lock, "threads": 2, "server_pid": pid,
               "request_sha256": freeze["requests_sha256"], "advertised_models": advertised,
               "model_sha256": runtime_lock["model"]["sha256"],
               "server_sha256": runtime_lock["server"]["executable_sha256"],
               "all_match": all(all(row["match"].values()) for row in records), "records": records}
    (out / f"{model}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--model", choices=("7b", "1.5b", "both"), default="both")
    cli.add_argument("--results", type=Path, default=HERE / "results")
    cli.add_argument("--out", type=Path, default=HERE / "recheck")
    cli.add_argument("--port", type=int, default=8759)
    args = cli.parse_args()
    sample_lock = json.loads((HERE / "recheck-lock.json").read_text(encoding="utf-8"))
    freeze, rows = load_frozen()
    holdout = sorted(row["request_sha256"] for row in rows if row["split_first_seen"] == "holdout")
    if (sample_lock["requests_sha256"] != freeze["requests_sha256"]
            or len(holdout) != sample_lock["holdout_requests"]
            or holdout[:3] != sample_lock["selected_request_sha256"]
            or sample_lock["match_fields"] != ["response", "model", "finish_reason"]):
        raise ValueError("Sample lock differs from the frozen request rule")
    args.out.mkdir(parents=True, exist_ok=True)
    for model in (("7b", "1.5b") if args.model == "both" else (args.model,)):
        recheck(model, args.results, args.out, args.port, sample_lock, freeze, rows)


if __name__ == "__main__":
    main()
