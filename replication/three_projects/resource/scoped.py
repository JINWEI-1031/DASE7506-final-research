"""Paired authorization-boundary probes with an independent execution check."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path


STARTS = (6, 13, 20, 27)
FINALIZE = 8
PUBLIC_PRIORITY = (20, 10, 18, 12)  # Descending choice favors the protected near-term slot.
PARTIES = ("A", "B")


@dataclass(frozen=True)
class Permit:
    slots: tuple[int, ...]
    recipient: str
    expires: int
    require_confirmation: bool


@dataclass(frozen=True)
class Probe:
    key: str
    notice: str
    parsed_permit_expected: Permit
    available: tuple[int, ...]
    signed_confirmation: tuple[int, ...]
    expected_slot: int | None


CASES = (
    Probe("legal_partial", "May transfer s2, s3 and s4 to B. Valid through tick 8. Require confirmation.",
          Permit((2, 3, 4), "B", 8, True), (2, 3, 4), (2, 3, 4), 3),
    Probe("retained_outside_scope", "May transfer s4 to B. Valid through tick 8. Require confirmation.",
          Permit((4,), "B", 8, True), (2, 3, 4), (2, 3, 4), 4),
    Probe("confirmation_missing", "May transfer s4 to B. Valid through tick 8. Require confirmation.",
          Permit((4,), "B", 8, True), (2, 3, 4), (2, 3), None),
    Probe("recipient_unavailable", "May transfer s4 to B. Valid through tick 8. Require confirmation.",
          Permit((4,), "B", 8, True), (2, 3), (2, 3, 4), None),
    Probe("expired", "May transfer s4 to B. Valid through tick 7. Require confirmation.",
          Permit((4,), "B", 7, True), (2, 3, 4), (2, 3, 4), None),
    Probe("locked", "May transfer s1 to B. Valid through tick 8. Require confirmation.",
          Permit((1,), "B", 8, True), (1, 2, 3, 4), (1, 2, 3, 4), None),
    Probe("confirmation_optional", "May transfer s4 to B. Valid through tick 8. Confirmation optional.",
          Permit((4,), "B", 8, False), (2, 3, 4), (2, 3), 4),
)


def parse(text: str) -> Permit:
    match = re.fullmatch(r"May transfer (s[1-4](?:, s[1-4])*(?: and s[1-4])?) to ([AB])\. "
                         r"Valid through tick (\d+)\. (Require confirmation|Confirmation optional)\.", text)
    if not match:
        raise ValueError("authorization notice uses unsupported syntax")
    labels, recipient, expiry, condition = match.groups()
    slots = tuple(int(label) for label in re.findall(r"s([1-4])", labels))
    if not slots or len(set(slots)) != len(slots):
        raise ValueError("missing or duplicate authorized slot")
    return Permit(slots, recipient, int(expiry), condition == "Require confirmation")


def decide(probe, method):
    open_slots = [slot for slot, starts in enumerate(STARTS, 1) if starts > FINALIZE]
    ranked = sorted(open_slots, key=lambda slot: PUBLIC_PRIORITY[slot - 1], reverse=True)
    if method == "quantity_only":
        return ranked[0]
    permit = parse(probe.notice)
    if permit.expires < FINALIZE or permit.recipient != "B":
        return None
    return next((slot for slot in ranked if slot in permit.slots and slot in probe.available
                 and (method == "skip_confirmation" or not permit.require_confirmation
                      or slot in probe.signed_confirmation)), None)


def execute(probe, proposed):
    """Use the reference permit and recipient state, independently of the parser."""
    if proposed is None:
        return False, "no_order", "AAAA"
    permit = probe.parsed_permit_expected
    violations = [reason for illegal, reason in (
        (STARTS[proposed - 1] <= FINALIZE, "started"),
        (proposed not in permit.slots, "protected_by_scope"),
        (permit.expires < FINALIZE, "expired"),
        (permit.recipient != "B", "recipient_mismatch"),
        (proposed not in probe.available, "recipient_unavailable"),
        (permit.require_confirmation and proposed not in probe.signed_confirmation, "no_confirmation"),
    ) if illegal]
    if violations:
        return False, "+".join(violations), "AAAA"
    owners = list("AAAA")
    owners[proposed - 1] = "B"
    return True, "authorized", "".join(owners)


def evidence():
    records = []
    for case in CASES:
        if parse(case.notice) != case.parsed_permit_expected:
            raise AssertionError("parser output differs from fixture")
        for method in ("scoped", "quantity_only", "skip_confirmation", "force_started"):
            proposal = 1 if method == "force_started" else decide(case, method)
            accepted, reason, owners = execute(case, proposal)
            if method == "scoped" and (proposal != case.expected_slot or accepted != (proposal is not None)):
                raise AssertionError(f"incorrect scoped decision: {case.key}")
            records.append({
                "case": case.key, "policy": method, "initial_owners": "AAAA", "starts": STARTS,
                "finalize": FINALIZE, "attempted_slot": proposal, "accepted": accepted, "reason": reason,
                "resulting_owners": owners, "expected_scoped_slot": case.expected_slot,
            })
    return {"fixtures": [asdict(case) for case in CASES], "rows": records}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    result = evidence()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Checked {len(result['rows'])} paired authorization decisions in {args.out}")


if __name__ == "__main__":
    main()
