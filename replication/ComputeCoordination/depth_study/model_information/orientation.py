"""Post-capture check of whether decisions align with the direction of dependence."""
import argparse
import json
from pathlib import Path

from design import ARMS, ROOT, read_jsonl, write_jsonl
from score import intervals


def simple_cue(case, mode):
    snapshot = case["snapshot"]
    early = ARMS[case["seat"]]
    if snapshot["receiver_has_current_quote"]:
        return "wait"
    work = snapshot["work_ticks"]
    horizon = snapshot["horizon"]

    def can_commit(arrival, authorization):
        _, deadline, notice = authorization
        return max(arrival, notice) + work <= min(deadline, horizon)

    if (all(can_commit(max(case["delays"]), authorization) for authorization in case["authorization"])
            and not any(can_commit(snapshot["fallback_arrival"], authorization)
                        for authorization in case["authorization"])):
        return early
    return early if case["probability_counts"][mode][0] > 4 else "wait"


def score(case, row):
    actions = row["modes"]["joint"]["actions"]
    a, b = actions["joint_a"], actions["joint_b"]
    matched = row["modes"]["joint"]["expected_utility"]
    swapped = (row["world_scores"]["joint_a"][b] + row["world_scores"]["joint_b"][a]) / 2
    randomized = (matched + swapped) / 2
    return {
        "case": row["case"], "seat": row["seat"], "profile": row["profile"],
        "joint_matched": matched, "joint_swapped": swapped,
        "joint_matched_minus_swapped": matched - swapped,
        "alignment_component": matched - randomized,
        "common_action_shift_vs_marginal": randomized - row["modes"]["marginal"]["expected_utility"],
        "common_action_shift_vs_reference": randomized - row["modes"]["reference"]["expected_utility"],
        "price_blind_cue_matches": sum(simple_cue(case, world) == row["exact_joint_actions"][world]
                                     for world in ("joint_a", "joint_b")),
    }


def summarize(rows):
    metrics = ("joint_matched_minus_swapped", "alignment_component",
               "common_action_shift_vs_marginal", "common_action_shift_vs_reference")
    return {
        "templates": len(rows), "price_blind_cue_matches": sum(row["price_blind_cue_matches"] for row in rows),
        "worlds": 2 * len(rows),
        "paired_intervals": intervals(rows, {key: [row[key] for row in rows] for key in metrics}),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "results" / "templates.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    cases = {case["case"]: case for case in read_jsonl(ROOT / "cases.jsonl")}
    scored = read_jsonl(args.input)
    if {row["case"] for row in scored} != set(cases) or len(scored) != len(cases):
        raise SystemExit("Input must contain every scorable template exactly once.")
    rows = [score(cases[row["case"]], row) for row in scored]
    groups = {"pooled": rows}
    for profile in ("switch", "wait_control", "early_control"):
        groups[profile] = [row for row in rows if row["profile"] == profile]
    summary = {group: summarize(subset) for group, subset in groups.items()}
    args.output.mkdir(parents=True, exist_ok=True)
    write_jsonl(args.output / "orientation_templates.jsonl", rows)
    (args.output / "orientation.json").write_bytes((json.dumps(summary, indent=2) + "\n").encode())
    print(f"Checked world-matched and world-swapped alignment on {len(rows)} templates.")


if __name__ == "__main__":
    main()
