"""Verify and replay the paper's evidence from an extracted replication archive."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


FIXED = "research_followup/fixed_price"
LOCAL = "research_followup/fixed_price_local"
INDEPENDENT = "research_followup/fixed_price_audit"
TARIFF_PROBE = "research_followup/fixed_price_tariff_probe"
FIXED_REBUILT = ("results.json", "conditions.csv", "pairs.csv")
PROBE_REBUILT = ("results.json", "conditions.jsonl")
LOCAL_RAW = f"{LOCAL}/raw_responses.jsonl"
INDEPENDENT_RESULT = f"{INDEPENDENT}/audit.json"
INITIAL_RESULT = f"{INDEPENDENT}/audit_initial.json"
PROBE_AUDIT_RESULT = f"{INDEPENDENT}/probe.json"
RENDER_SCRIPT = "ComputeCoordination/paper/typeset_revision/render.py"
REVISION_FILES = (
    *(f"{FIXED}/{name}" for name in (
        "design.py", "score.py", "report.py", "lock.json", "cases.jsonl", "requests.jsonl",
        "hosted_requests.jsonl", "hosted_attempts.jsonl", "hosted_records.jsonl", "hosted_session.json",
        "hosted_failure.json", "deepseek_resume.py", "deepseek_continuation_lock.json",
        "deepseek_continuation_requests.jsonl", "deepseek_continuation_attempts.jsonl",
        "deepseek_continuation_records.jsonl", "deepseek_continuation_session.json",
    )),
    *(f"{LOCAL}/{name}" for name in (
        "capture.py", "request_manifest.json", "requests.jsonl", "capture.json", "attempts.jsonl",
    )),
    f"{INDEPENDENT}/audit.py", f"{INDEPENDENT}/probe.py", LOCAL_RAW,
    INDEPENDENT_RESULT, INITIAL_RESULT, PROBE_AUDIT_RESULT,
    *(f"{FIXED}/results/{name}" for name in FIXED_REBUILT),
    *(f"{TARIFF_PROBE}/{name}" for name in (
        "study.py", "PROTOCOL.md", "pairs.jsonl", "requests.jsonl", "request_manifest.json",
        "attempts.jsonl", "capture.json", "raw_responses.jsonl", *PROBE_REBUILT,
    )),
)


def verify_inventory(root):
    root = root.resolve()
    inventory = json.loads((root / "evidence_manifest.json").read_bytes())
    for name, expected in inventory["sha256"].items():
        file = (root / name).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise ValueError(f"Invalid or missing evidence file: {name}")
        if hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Evidence file differs from archive snapshot: {name}")
    if release := inventory.get("paper_release"):
        hashes = inventory["sha256"]
        current_hash = hashes[release["current"]]
        latest = release.get("latest_snapshot")
        if current_hash != release["sha256"] or (latest and hashes[latest] != current_hash):
            raise ValueError("Current manuscript and latest review snapshot are inconsistent")
        if (copy := release.get("distribution_copy")) and hashes[copy] != current_hash:
            raise ValueError("Top-level manuscript copy is inconsistent")
        if (pdf := release.get("english_pdf")) and hashes[pdf] != release["english_pdf_sha256"]:
            raise ValueError("The English PDF hash differs from the release record")
        if (review := release.get("review_collection")) and review not in hashes:
            raise ValueError("The consolidated review is absent from the release inventory")
    return inventory


def run(logs, root, name, script, *args, expected=()):
    env = {k: v for k, v in os.environ.items()
           if not any(marker in k.upper() for marker in ("API_KEY", "ACCESS_TOKEN", "PASSWORD", "SECRET", "PYTHONPATH"))}
    original = {path: (root / path).read_bytes() for path in expected}
    for path in original:
        (root / path).unlink()
    log = logs / f"{name}.log"
    with log.open("w", encoding="utf-8") as output:
        code = subprocess.run(
            [sys.executable, "-B", "-E", "-X", "utf8", script, *map(str, args)], cwd=root,
            env=env, stdout=output, stderr=subprocess.STDOUT,
        ).returncode
    if code:
        raise RuntimeError(f"{name} failed with exit code {code}. See {log}.")
    for path, contents in original.items():
        if (root / path).read_bytes() != contents:
            raise ValueError(f"{name} did not recreate the archived output {path}.")
    if original:
        rebuilt = logs / name
        rebuilt.mkdir(exist_ok=True)
        for path in original:
            shutil.copyfile(root / path, rebuilt / Path(path).name)
    print(f"{name}: verified", flush=True)


def check_rebuilt(expected, generated):
    expected_data = expected.read_bytes()
    if expected_data != generated.read_bytes():
        raise ValueError(f"{generated} does not match the archived file {expected}.")
    return hashlib.sha256(expected_data).hexdigest()


def replay_fixed(study, output):
    run(output, study, "fixed_price_local", f"{LOCAL}/capture.py", "verify")

    scored = output / "fixed_price_scores"
    run(output, study, "fixed_price_scores", f"{FIXED}/report.py", "--local",
        LOCAL_RAW, "--out", scored)
    score_hashes = {f"{FIXED}/results/{name}":
                    check_rebuilt(study / FIXED / "results" / name, scored / name)
                    for name in FIXED_REBUILT}

    run(output, study, "fixed_price_tariff_capture", f"{TARIFF_PROBE}/study.py", "verify")
    probe = output / "fixed_price_tariff_scores"
    run(output, study, "fixed_price_tariff_scores", f"{TARIFF_PROBE}/study.py", "score", "--out", probe)
    probe_hashes = {f"{TARIFF_PROBE}/{name}":
                    check_rebuilt(study / TARIFF_PROBE / name, probe / name)
                    for name in PROBE_REBUILT}

    audit_hashes = {}
    for label, script, reference, flags in (
        ("fixed_price_independent_initial", "audit.py", INITIAL_RESULT, ("--initial-only",)),
        ("fixed_price_independent", "audit.py", INDEPENDENT_RESULT, ()),
        ("fixed_price_tariff_independent", "probe.py", PROBE_AUDIT_RESULT, ()),
    ):
        rebuilt = output / f"{label}.json"
        run(output, study, label, f"{INDEPENDENT}/{script}", *flags, "--out", rebuilt)
        audit_hashes[reference] = check_rebuilt(study / reference, rebuilt)
    return {
        "local_capture": "verified",
        "primary_output_sha256": score_hashes,
        "tariff_capture": "verified",
        "tariff_output_sha256": probe_hashes,
        "independent_output_sha256": audit_hashes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("paper_replay_logs"), help="new output directory")
    parser.add_argument("--suite", choices=("paper", "full", "verify"), default="paper",
                        help="paper results, full historical suite, or hashes only")
    parser.add_argument("--check-pdf", action="store_true",
                        help="Compare PDF text against the manuscript and verify the page limit")
    parser.add_argument("--sdsc", type=Path)
    parser.add_argument("--hpc2n", type=Path)
    parser.add_argument("--azure", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    output = args.out.resolve()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or later is required")
    if output.exists():
        parser.error("Choose a new output directory")
    inventory = verify_inventory(root)
    release = inventory.get("paper_release", {})
    if args.check_pdf and (args.suite == "verify" or "english_pdf" not in release):
        parser.error("--check-pdf requires a revised release and the paper or full suite")
    if args.suite == "verify":
        print(f"Verified {len(inventory['sha256'])} evidence files.")
        return
    if (args.sdsc is None) != (args.hpc2n is None):
        parser.error("Supply both --sdsc and --hpc2n")
    output.mkdir(parents=True)
    fixed_verification = None
    with TemporaryDirectory(prefix="7506-paper-") as temporary:
        staging = Path(temporary)
        for name in inventory["sha256"]:
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, target)
        study = staging / "ComputeCoordination"
        if args.check_pdf:
            run(output, staging, "english_pdf", RENDER_SCRIPT, release["current"],
                "--out", release["english_pdf"], "--check")
        run(output, study, "same_label_archive", "research_followup/blinded_models/archive_audit.py",
            expected=("research_followup/blinded_models/archive_results.json",
                      "research_followup/blinded_models/archive_actions.jsonl"))
        run(output, study, "blinded_models", "research_followup/paper_data_audit/analyze.py",
            expected=("research_followup/paper_data_audit/results.json",))
        run(output, study, "tariff_ablation", "research_followup/model/analyze.py",
            "--out", output / "tariff_ablation")
        run(output, study, "native_outcomes", "research_followup/paper_data_audit/verify_native.py")
        run(output, study, "review_evidence", "research_followup/paper_data_audit/verify_review_evidence.py")
        if inventory.get("fixed_price_replay"):
            fixed_verification = replay_fixed(study, output)
        run(output, study, "mamubench", "supplements/mamubench/summarize.py")
        run(output, study, "mamubench_model_probes", "research_followup/paper_data_audit/verify_mamubench_probes.py")
        ignored = []
        for stage in inventory["optional_stages"]:
            if stage["included"]:
                run(output, study, stage["name"], *stage["command"], expected=stage["recreates"])
            else:
                ignored.append(stage["name"])
        run(output, study, "historical_core", "reproduce.py", "--out", output / "historical_core")
        if args.suite == "full":
            traces = {kind: path.resolve(strict=True) for kind in ("sdsc", "hpc2n", "azure")
                      if (path := getattr(args, kind)) is not None}
            trace_args = [item for kind, path in traces.items() for item in (f"--{kind}", path)]
            run(output, study, "historical_full", "research_followup/verification/reproduce_followup.py",
                "--out", output / "historical_full", *trace_args)
    verification = {"verified_files": len(inventory["sha256"]), "profile": inventory["profile"],
                    "suite": args.suite, "optional_stages_not_in_snapshot": ignored}
    if fixed_verification is not None:
        verification["fixed_price_replay"] = fixed_verification
    if args.check_pdf:
        verification["english_pdf"] = {"source_and_layout": "verified", "sha256": release["english_pdf_sha256"]}
    (output / "verification.json").write_text(json.dumps(verification, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {verification['verified_files']} initial evidence files. Logs: {output}")


if __name__ == "__main__":
    main()
