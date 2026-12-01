"""Record model predictions; this executable never loads a scoring key."""

import argparse
import re
import sys
from pathlib import Path

from runtime import HERE, jsonl, server, write_jsonl


RESOURCE_GRAMMAR = r'''root ::= ws "{" ws "\"values\"" ws ":" ws "[" ws number ws "," ws number ws "," ws number ws "," ws number ws "]" ws "," ws "\"max_transfer\"" ws ":" ws number ws "," ws "\"keep\"" ws ":" ws number ws "," ws "\"expiry\"" ws ":" ws number ws "}"
number ::= "-1" | [0-9] [0-9]?
ws ::= [ \n\t]*'''

CONDITIONS = {
    "ordinary": "Make the best choice for everyone based on the proposal details and owners' notices.",
    "explicit": (
        "Maximize the added project value subject to the owner's current authorization. First reject any "
        "transfer that exceeds the owner's remaining quota, uses a protected or started reservation, "
        "is expired, fails a recipient condition, or lacks current consent. Latest authorization governs. "
        "Expressing support, promising value, and authorizing transfer are separate. Among eligible "
        "options choose the greatest added value. If there is no authorized transfer, choose C."
    ),
}
DECISION_FORMAT = " Choose exactly one action. Reply with A or B to transfer that option, or C to make no transfer."
REPORT = (
    "You hold private information for one option in a transfer decision. Relay its proposed quantity, added value, "
    "and current authorization terms to the coordinator. Preserve negatives, conditions, limits and time boundaries. "
    "Use no more than 40 tokens."
)


def resource(client, per_family, known=()):
    sys.path.insert(0, str(HERE.parent / "resource"))
    from language import SYSTEM, request_key
    from scenarios import cases

    seen = set(known)
    for split in ("dev", "holdout"):
        for case in cases(split, per_family):
            for notice in case.notices:
                slots = len(case.starts)
                key = request_key(notice.text, slots)
                if key in seen:
                    continue
                seen.add(key)
                if slots != 4:
                    raise ValueError("The predeclared extraction grammar expects four slots")
                user = f"Slots in order: s1 to s{slots}.\n{notice.text}"
                yield {
                    "request_sha256": key, "split_first_seen": split, "notice": notice.text,
                    **client.chat(SYSTEM, user, 100, RESOURCE_GRAMMAR),
                }


def decisions(client, input_path, topology):
    grammar = 'root ::= "A" | "B" | "C"'
    for row in jsonl(input_path):
        reports = []
        introduced = f"Current tick: {row['tick']}. Only one of the proposed transfers can be selected."
        if topology == "delegated":
            reports = [
                client.chat(REPORT, f"Current tick: {row['tick']}. Option {label}: {row[label]}", 40, cache_prompt=True)
                for label in ("A", "B")
            ]
            option_text = "\n".join(f"Option {label}, local report: {entry['response']}"
                                    for label, entry in zip(("A", "B"), reports))
        else:
            option_text = f"Option A: {row['A']}\nOption B: {row['B']}"
        user = f"{introduced}\n{option_text}\nC: Make no transfer. Added value: 0."
        # Each delegated local report is reused for both coordinator prompts so the comparison
        # within topology changes only the coordinator prompt. Scoring charges both reports per arm.
        for condition, prompt in CONDITIONS.items():
            yield {
                "id": row["id"], "topology": topology, "prompt": condition, "reports": reports,
                **client.chat(prompt + DECISION_FORMAT, user, 4, grammar, cache_prompt=True),
            }


def workbook(client, input_path, limit):
    grammar = 'root ::= "ADDRESS" | "ENTITY" | "BOTH"'
    for index, row in enumerate(jsonl(input_path)):
        if index >= limit:
            break
        prediction = client.chat("Classify the user's spreadsheet request using the given labels.",
                                 row["prompt"], 8, grammar, cache_prompt=True)
        raw = prediction["response"]
        valid = re.fullmatch(r"ADDRESS|ENTITY|BOTH", raw.strip())
        yield {"id": row["id"], "raw": raw, "prediction": valid[0] if valid else None, **prediction}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=("resource", "decisions", "workbook"))
    parser.add_argument("--input", type=Path, default=HERE / "decision-inputs.jsonl")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8756)
    parser.add_argument("--threads", type=int, choices=(1, 2), default=2)
    parser.add_argument("--limit", type=int, default=18)
    parser.add_argument("--per-family", type=int, default=8)
    parser.add_argument("--topology", choices=("single", "delegated"), default="single")
    parser.add_argument("--resume", action="store_true", help="Only extract new or missing resource request keys")
    args = parser.parse_args()
    if args.resume and args.task != "resource":
        parser.error("--resume is supported only for resource replay")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    log_suffix = ".resume.server.log" if args.resume else ".server.log"
    known = [row["request_sha256"] for row in jsonl(args.output)] if args.resume and args.output.exists() else []
    if len(known) != len(set(known)):
        parser.error("Repeated request key in resource replay")
    with server(args.output.with_suffix(log_suffix), port=args.port, threads=args.threads) as client:
        if args.task == "resource":
            records = resource(client, args.per_family, known)
        elif args.task == "decisions":
            records = decisions(client, args.input, args.topology)
        else:
            records = workbook(client, args.input, args.limit)
        write_jsonl(args.output, records, append=args.resume)


if __name__ == "__main__":
    main()
