"""Apply the sealed opening-time compatibility adapter and score the bank."""

import json
import sys

from cohort_design import ROOT, digest
import score

AMENDMENT = ROOT / "scoring_amendment.json"
FROZEN_INPUTS = ("score_heldout.py", "SCORING_AMENDMENT.md", "freeze.json")
run_branch = score.run_branch


def with_opening_gate(snapshot, row, arm):
    arrivals, window, revision, count = row
    if window is not None:
        opening, closing, notice = window
        window = [opening, closing, max(opening, notice)]
    return run_branch(snapshot, (arrivals, window, revision, count), arm)


def manifest():
    return {name: digest((ROOT / name).read_bytes().replace(b"\r\n", b"\n")) for name in FROZEN_INPUTS}


if __name__ == "__main__":
    if sys.argv[1:] == ["--seal-amendment"]:
        if AMENDMENT.exists() or (ROOT / "results.json").exists():
            raise SystemExit("The scoring amendment requires a new, unscored run.")
        AMENDMENT.write_bytes(json.dumps(manifest(), sort_keys=True, indent=2).encode() + b"\n")
    elif not sys.argv[1:]:
        if manifest() != json.loads(AMENDMENT.read_bytes()):
            raise SystemExit("Scoring amendment hash mismatch.")
        score.run_branch = with_opening_gate
        score.main()
    else:
        raise SystemExit("Use --seal-amendment once, or no arguments to score.")
