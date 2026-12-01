"""Fetch both pinned official Qwen 7B GGUF shards using the scale study's downloader."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "resource_scale"))
import fetch_model


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workers", type=int, default=8, choices=range(1, 9))
    cli.add_argument("--shard", type=int, choices=(1, 2))
    args = cli.parse_args()
    lock = json.loads((HERE / "weights.json").read_text(encoding="utf-8"))
    for index, shard in enumerate(lock["shards"], 1):
        if args.shard and index != args.shard:
            continue
        fetch_model.CONFIG = {**shard, "url": lock["url_prefix"] + shard["filename"]}
        fetch_model.fetch(HERE / "models" / shard["filename"], args.workers)


if __name__ == "__main__":
    main()
