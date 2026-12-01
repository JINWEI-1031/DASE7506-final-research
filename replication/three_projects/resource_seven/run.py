"""Run the matched Qwen 7B study with the same request capture and workbook executor."""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCALE = HERE.parent / "resource_scale"
WORK = HERE.parent / "workbook" / "extension"
sys.path.insert(0, str(SCALE))
from capture import capture, traced_server


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("task", choices=("resource", "workbook", "all"))
    cli.add_argument("--port", type=int, default=8758)
    cli.add_argument("--threads", type=int, choices=(1, 2), default=2)
    cli.add_argument("--split", choices=("all", "holdout"), default="all")
    cli.add_argument("--out", type=Path, default=HERE / "results")
    args = cli.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    weights = json.loads((HERE / "weights.json").read_text(encoding="utf-8"))
    lock = json.loads((SCALE / "runtime-lock.json").read_text(encoding="utf-8"))
    for shard in weights["shards"]:
        with (HERE / "models" / shard["filename"]).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != shard["sha256"]:
                raise ValueError(f"Weight digest mismatch for {shard['filename']}")
    first = weights["shards"][0]
    lock["model"] = {"name": weights["model"], "sha256": first["sha256"],
                     "filename": str(HERE / "models" / first["filename"])}
    lock["server"]["executable"] = str((SCALE / lock["server"]["executable"]).resolve())
    args.lock = args.out / "local-lock.json"
    args.lock.write_text(json.dumps(lock, indent=2), encoding="utf-8")
    args.model = args.server = None
    if args.task in ("resource", "all"):
        args.output = args.out / "predictions.jsonl"
        args.resume = args.output.exists()
        capture(args)
    if args.task in ("workbook", "all"):
        folder = args.out / "workbook"
        folder.mkdir(exist_ok=True)
        with traced_server(args.lock, folder / "inference.log", args.port, args.threads):
            subprocess.run([sys.executable, str(WORK / "infer_on_server.py"), "--port", str(args.port),
                            "--model", weights["model"], "--output", str(folder / "predictions.jsonl")], check=True)
        subprocess.run([sys.executable, str(WORK / "execute.py"), "--official-zip",
                        str(HERE.parent / "data" / "SpreadsheetBench2_public_example.zip"),
                        "--predictions", str(folder / "predictions.jsonl"), "--out", str(folder)], check=True)


if __name__ == "__main__":
    main()
