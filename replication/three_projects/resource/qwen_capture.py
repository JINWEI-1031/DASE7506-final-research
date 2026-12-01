"""Regenerate the optional constrained Qwen responses from a running localhost server."""

from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

from language import SYSTEM, request_key
from scenarios import cases


MODEL = "Qwen2.5-0.5B-Instruct-Q4_K_M"
GRAMMAR = r'''root ::= ws "{" ws "\"values\"" ws ":" ws "[" ws number ws "," ws number ws "," ws number ws "," ws number ws "]" ws "," ws "\"max_transfer\"" ws ":" ws number ws "," ws "\"keep\"" ws ":" ws number ws "," ws "\"expiry\"" ws ":" ws number ws "}"
number ::= "-1" | [0-9] [0-9]?
ws ::= [ \n\t]*'''


def capture(endpoint, output):
    seen = set()
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as target:
        for split in ("dev", "holdout"):
            for case in cases(split):
                for notice in case.notices:
                    slots = len(case.starts)
                    key = request_key(notice.text, slots)
                    if key in seen:
                        continue
                    if slots != 4:
                        raise ValueError("the original Qwen grammar expects four slots")
                    body = {
                        "model": MODEL,
                        "messages": [{"role": "system", "content": SYSTEM},
                                     {"role": "user", "content": f"Slots in order: s1 to s{slots}.\n{notice.text}"}],
                        "temperature": 0, "seed": 7506, "max_tokens": 100, "cache_prompt": False,
                        "grammar": GRAMMAR,
                    }
                    request = urllib.request.Request(endpoint, data=json.dumps(body).encode("utf-8"),
                                                     headers={"Content-Type": "application/json"})
                    started = time.perf_counter()
                    with client.open(request, timeout=180) as response:
                        data = json.load(response)
                    completion = data["choices"][0]
                    row = {"request_sha256": key, "split_first_seen": split, "notice": notice.text,
                           "model": MODEL, "response": completion["message"]["content"],
                           "finish_reason": completion["finish_reason"], "input_tokens": data["usage"]["prompt_tokens"],
                           "output_tokens": data["usage"]["completion_tokens"],
                           "wall_seconds": round(time.perf_counter() - started, 6)}
                    target.write(json.dumps(row, ensure_ascii=False) + "\n")
                    target.flush()
                    seen.add(key)
    print(f"Captured {len(seen)} Qwen notices in {output}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--endpoint", default="http://127.0.0.1:8756/v1/chat/completions")
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    capture(args.endpoint, args.out)
