"""Rebuild the expanded study from its frozen local evidence, without network access."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from time import perf_counter


ROOT = Path(__file__).resolve().parent
STUDY = ROOT / "depth_study"
DEFAULT_OUT = ROOT / "reproduction_depth"
MANIFEST = STUDY / "expected_sha256.json"
FROZEN_DIRECTORIES = (STUDY, *(ROOT / name for name in (
    "core", "deepseek_experiment", "paper", "qwen_witness", "readable_data", "reproduction", "supplements", "verification",
)))


def digest(path):
    data = path.read_bytes()
    if path.suffix != ".gz":
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def check_files(directory, expected):
    hashes = {}
    for name, required in expected.items():
        path = directory / name
        actual = digest(path)
        if actual != required:
            raise ValueError(f"SHA-256 mismatch for {path}: expected {required}, found {actual}")
        hashes[name] = actual
    return hashes


def run(relative_script, *arguments):
    script = STUDY / relative_script
    subprocess.run(
        [sys.executable, "-B", "-E", "-X", "utf8", "-W", "ignore:Unknown solver options:UserWarning",
         str(script), *map(str, arguments)],
        cwd=script.parent,
        check=True,
    )


def run_policy(output, refit):
    run("policy/run.py", "witness", "--out", output)
    if refit:
        run("policy/run.py", "fit", "--out", output)
    else:
        for name in ("frozen_fit.json", "train_probes.jsonl", "validation_probes.jsonl"):
            copyfile(STUDY / "policy" / "results" / name, output / name)
    run("policy/run.py", "test", "--out", output)
    run("policy/diagnostics.py", "--results", output)


def run_live(output):
    output.mkdir(parents=True, exist_ok=True)
    for name in ("host.json", "trials.jsonl"):
        copyfile(STUDY / "live" / "evaluation" / name, output / name)
    run("live/verify.py", STUDY / "live" / "manifest.json", output)


def run_model(output):
    run("model_information/score.py", "--output", output)
    run("model_information/check.py", "--results", output)
    run("model_information/orientation.py", "--input", output / "templates.jsonl", "--output", output)


def run_transfer(output):
    run("model_information/cost_transfer/tariff.py", "score", "--output", output)
    run("model_information/cost_transfer/check.py", "--results", output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT,
                        help="Output directory, defaulting to reproduction_depth/")
    parser.add_argument("--refit-policy", action="store_true",
                        help="Rebuild the historical policy fit before scoring the frozen tests")
    args = parser.parse_args()
    output = args.out.resolve()
    if ROOT.is_relative_to(output) or any(output.is_relative_to(path) for path in FROZEN_DIRECTORIES):
        parser.error("Use an output directory separate from the frozen inputs and report")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        parser.error("Use an empty output directory so a failed run cannot leave mixed results")
    try:
        import numpy
        import scipy
    except ImportError:
        parser.error("Install depth_study/requirements.txt with this Python interpreter")
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or later is required")

    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))
    input_hashes = check_files(ROOT, expected["inputs"])
    output.mkdir(parents=True, exist_ok=True)
    stages = (
        ("policy", lambda dest: run_policy(dest, args.refit_policy)),
        ("policy_replication", lambda dest: run("policy/replicate.py", "test", "--frozen-fit",
                                                 output / "policy" / "frozen_fit.json", "--out", dest)),
        ("certificate", lambda dest: run("certificate/replay.py", "--out", dest)),
        ("live", run_live),
        ("economics", lambda dest: run("economics/reprice.py", "--out", dest)),
        ("model_information", run_model),
        ("cost_transfer", run_transfer),
        ("qwen", lambda dest: run("model_information/qwen/independent_check.py", "--output", dest)),
        ("trace", lambda dest: run("trace/replay.py", "--out", dest)),
    )
    stages_report = {}
    start = perf_counter()
    for label, action in stages:
        section_start = perf_counter()
        stage_output = output / label
        action(stage_output)
        checked = check_files(stage_output, expected["outputs"][label])
        stages_report[label] = {
            "elapsed_seconds": round(perf_counter() - section_start, 3),
            "artifact_count": len(checked),
            "sha256": checked,
        }
        print(f"Verified {label}: {len(checked)} files", flush=True)

    report = {
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0],
        "numpy": numpy.__version__,
        "scipy": scipy.__version__,
        "hash_convention": "SHA-256 of original gzip bytes or text bytes with CRLF normalized to LF",
        "refit_policy": args.refit_policy,
        "input_artifact_count": len(input_hashes),
        "input_sha256": input_hashes,
        "stages": stages_report,
        "elapsed_seconds": round(perf_counter() - start, 3),
    }
    manifest = output / "verification.json"
    manifest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Verified {sum(stage['artifact_count'] for stage in stages_report.values())} outputs. {manifest}")


if __name__ == "__main__":
    main()
