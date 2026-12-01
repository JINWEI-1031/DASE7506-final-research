"""Rebuild and verify the causal, selective-inquiry, and archived DeepSeek results."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CORE = ROOT / "core"
SELECTIVE = CORE / "round3" / "selective"
DEEPSEEK = ROOT / "deepseek_experiment"
STEPS = (
    ("causal", CORE / "causal" / "run.py"),
    ("selective", SELECTIVE / "study.py"),
    ("selective_prospective", SELECTIVE / "extension.py"),
)


def digest(path):
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def verify_stage(destination, label, expected):
    checked = {}
    for name, sha256 in expected.items():
        if name.split("/", 1)[0] != label:
            continue
        path = destination / name
        actual = digest(path)
        if actual != sha256:
            raise SystemExit(f"SHA-256 mismatch for {name}: expected {sha256}, got {actual}")
        checked[name] = actual
    print(f"Verified {len(checked)} {label} outputs.", flush=True)
    return checked


def run_step(script, *arguments):
    subprocess.run(
        [sys.executable, "-B", "-E", "-X", "utf8", str(script), *map(str, arguments)],
        cwd=script.parent, check=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "reproduction",
                        help="Directory for regenerated outputs and the hash report")
    parser.add_argument("--core-only", action="store_true",
                        help="Run the causal and selective-inquiry experiments only")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or newer is required")
    destination = args.out.resolve()
    if destination == ROOT or destination.is_relative_to(CORE) or destination.is_relative_to(DEEPSEEK):
        parser.error("Choose a separate output directory outside the frozen inputs")
    expected = json.loads((CORE / "expected_sha256.json").read_text(encoding="utf-8"))
    checked = {}
    for label, script in STEPS:
        run_step(script, "evaluate", "--out", destination / label)
        checked.update(verify_stage(destination, label, expected))
    if not args.core_only:
        run_step(DEEPSEEK / "evaluate.py", "--output", destination / "deepseek")
        expected_deepseek = json.loads((DEEPSEEK / "expected_sha256.json").read_text(encoding="utf-8"))
        checked.update(verify_stage(destination, "deepseek", expected_deepseek))
    report = {
        "python": sys.version.split()[0],
        "hash_convention": "SHA-256 of uncompressed content with LF line endings",
        "sha256_outputs": checked,
    }
    (destination / "verification.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"All {len(checked)} output hashes match. Results: {destination}")


if __name__ == "__main__":
    main()
