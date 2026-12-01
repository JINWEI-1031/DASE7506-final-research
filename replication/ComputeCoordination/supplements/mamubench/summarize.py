"""Recalculate the MAMUBench fixed-versus-selective comparisons."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
ARMS = ("coordinator", "team_silent", "fixed", "selective", "autopilot")
MATCH_METRICS = ("welfare", "optimum", "welfare_over_opt", "met_jobs",
                 "jobs_total", "spent_tokens", "wasted_tokens")
CELL_METRICS = ("welfare_over_opt", "dms_sent", "spent_tokens", "wasted_tokens", "met_jobs")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def summarize(rows, cells):
    paired = defaultdict(dict)
    grouped = defaultdict(list)
    for row in rows:
        key = row["scenario"], row["epoch"]
        arm = row["arm"]
        if (arm not in ARMS or arm in paired[key] or row["prompt"] != "rule"
                or not row["ran_to_completion"] or not row["roster_ok"]):
            raise ValueError(f"Unexpected or duplicate episode: {key}, {arm}")
        paired[key][arm] = row
        grouped[row["scenario"], arm].append(row)
    for key, group in paired.items():
        if set(group) != set(ARMS) or len({row["seed"] for row in group.values()}) != 1:
            raise ValueError(f"Incomplete or unpaired episode block: {key}")
    if len(rows) != 175 or len(paired) != 35 or len(grouped) != 35:
        raise ValueError("Expected seven scenarios, five epochs and five conditions")
    for cell in cells:
        group = grouped[cell["scenario"], cell["arm"]]
        if cell["episodes"] != len(group) or cell["prompt"] != "rule":
            raise ValueError(f"Unexpected cell membership: {cell}")
        for metric in CELL_METRICS:
            if cell[metric] != mean(row[metric] for row in group):
                raise ValueError(f"Recorded mean differs for {metric}: {cell}")
    if len({(cell["scenario"], cell["arm"]) for cell in cells}) != len(grouped):
        raise ValueError("Recorded cell means do not cover the design")
    pairs = [(block["fixed"], block["selective"]) for block in paired.values()]
    equal = sum(all(fixed[m] == selective[m] for m in MATCH_METRICS) for fixed, selective in pairs)
    fixed_dms = sum(fixed["dms_sent"] for fixed, _ in pairs)
    selective_dms = sum(selective["dms_sent"] for _, selective in pairs)
    return {
        "scripted_episodes": len(rows),
        "fixed_selective_pairs": len(pairs),
        "equal_fixed_selective_pairs": equal,
        "matched_metrics": MATCH_METRICS,
        "fixed_direct_messages": fixed_dms,
        "selective_direct_messages": selective_dms,
        "direct_message_reduction_percent": (fixed_dms - selective_dms) / fixed_dms * 100,
        "cells": cells,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readouts", type=Path, default=HERE / "recorded" / "rule",
                        help="Folder containing episodes.json and cells.json")
    args = parser.parse_args()
    report = summarize(read_json(args.readouts / "episodes.json"), read_json(args.readouts / "cells.json"))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
