"""Recompute the follow-up evidence in scratch and compare it with the archived results."""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from package_evidence import DRAFT_OPTIONAL_FILES, ROOT, selected_files


FOLLOWUP = Path("research_followup")
KEY_NAMES = ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "QWEN_API_KEY", "OPENAI_API_KEY")


def without_credentials():
    return {key: value for key, value in os.environ.items()
            if key.upper() not in KEY_NAMES and key.upper() != "PYTHONPATH"}


def run(work, script, *args, stage_log):
    script = work / script
    with stage_log.open("w", encoding="utf-8") as log:
        result = subprocess.run((sys.executable, "-B", "-E", "-X", "utf8", str(script), *map(str, args)),
                                cwd=script.parent, env=without_credentials(), stdout=log,
                                stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"{script.name} exited with {result.returncode}. See {stage_log}.")


def compared_sha(path):
    data = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    if path.suffix == ".json":
        data = json.dumps(json.loads(data), sort_keys=True, separators=(",", ":")).encode("utf-8")
    else:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def check_artifacts(source, output, paths):
    checked = {}
    for relative in paths:
        expected = compared_sha(source / relative)
        got = compared_sha(output / relative)
        if got != expected:
            raise ValueError(f"{relative}: expected {expected}, got {got}")
        checked[relative] = got
    return {"status": "matched", "artifacts": checked}


def check_bundle(root):
    root = root.resolve()
    catalog = root / "SHA256SUMS.txt"
    if not catalog.exists():
        return {"status": "not_present_in_checkout"}
    checked = set()
    for line in catalog.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        path = (root / name).resolve()
        if not path.is_relative_to(root) or path in checked:
            raise ValueError(f"Unsafe or duplicate catalog member: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Bundle content differs from catalog: {name}")
        checked.add(path)
    draft = any(not (root / name).is_file() for name in DRAFT_OPTIONAL_FILES)
    selected = {path.resolve() for path in selected_files(root, draft=draft)}
    if checked != selected:
        raise ValueError("Bundle catalog differs from selected evidence")
    return {"status": "matched", "files": len(checked)}


def snapshot(path):
    draft = any(not (ROOT / name).is_file() for name in DRAFT_OPTIONAL_FILES)
    for source in selected_files(ROOT, draft=draft):
        dest = path / source.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)


def followup(work, output, sdsc, hpc2n, azure):
    stages = {}

    def score(name, script, references, *args, generated=None):
        start = perf_counter()
        destination = output / name
        destination.mkdir()
        family = {"blinded_archive": "blinded_models",
                  "blinded_stress": "blinded_models/stress"}.get(name, name)
        if generated is not None:
            for relative in references:
                (generated / relative).unlink()
        run(work, FOLLOWUP / family / script, *args, stage_log=destination / "run.log")
        archived = ROOT / FOLLOWUP / family
        artifacts = check_artifacts(archived, generated or destination, references)
        if generated is not None:
            for relative in references:
                copy = destination / relative
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(generated / relative, copy)
        stages[name] = {"seconds": round(perf_counter() - start, 3), **artifacts}
        print(f"{name}: {len(references)} matching outputs", flush=True)
        return destination

    follow = work / FOLLOWUP
    score("dispatch", "analyze.py", ("results.json", "cluster_totals.csv"), generated=follow / "dispatch")
    score("policy", "run.py", ("results/cluster_scores.csv", "results/contrasts.csv", "results/summary.json"),
          "--out", output / "policy" / "results")
    run(work, FOLLOWUP / "policy" / "check_scores.py", output / "policy" / "results",
        stage_log=output / "policy" / "independent.log")
    score("model", "analyze.py", ("results/summary.json", "results/templates.csv"),
          "--out", output / "model" / "results")
    score("native", "analyze.py", ("results/summary.json", "results/trials.csv"),
          follow / "native" / "recorded", output / "native" / "results")
    freeze = json.loads((follow / "native" / "recorded" / "freeze.json").read_bytes())
    for relative, expected in freeze["sources"].items():
        if hashlib.sha256((work / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Native capture source differs from its freeze: {relative}")
    stages["native"]["capture_source_hashes_checked"] = len(freeze["sources"])
    score("blinded_archive", "archive_audit.py", ("archive_results.json", "archive_actions.jsonl"),
          generated=follow / "blinded_models")
    fresh = output / "blinded_fresh"
    fresh.mkdir()
    results = fresh / "audit.json"
    run(work, FOLLOWUP / "blinded_models" / "audit_fresh.py", stage_log=results)
    blinded = json.loads(results.read_text(encoding="utf-8"))
    stages["blinded_fresh"] = {"status": "offline_scores_matched",
                               "oracle": blinded["verification"],
                               "provider_network_attempts_archived": blinded["provider_attempts"],
                               "provider_network_retries": blinded["retries"],
                               "response_ledger_sha256": blinded["ledger_sha256"],
                               "archived_models": {name: sum(row["observed_corners"] for row in model["strata"].values())
                                                   for name, model in blinded["models"].items()}}
    score("blinded_stress", "stress.py", ("stress_results.json",), generated=follow / "blinded_models" / "stress")
    score("wait_option", "study.py", ("results/summary.json", "results/pairs.csv.gz"),
          "evaluate", generated=follow / "wait_option")
    queue = follow / "interference"
    standalone = [
        ("owner_priority", "owner_priority", "verify.py", "results.json"),
        ("interference", "interference", "independent.py", "independent_results.json"),
    ]
    if (queue / "independent_grid.py").is_file():
        standalone.append(("interference_grid", "interference", "independent_grid.py", "independent_grid_results.json"))
    for label, family, script, result in standalone:
        destination = output / label
        destination.mkdir()
        run(work, FOLLOWUP / family / script, stage_log=destination / result)
        stages[label] = check_artifacts(ROOT / FOLLOWUP / family, destination, (result,))
        print(f"{label}: 1 matching output", flush=True)
    if sdsc is None:
        stages["trace_transfer"] = {"status": "requires_two_local_pinned_trace_files"}
    else:
        score("trace_transfer", "study.py", ("results.json",),
              "--sdsc", sdsc, "--hpc2n", hpc2n, "--out", output / "trace_transfer" / "results.json")
    if azure is None:
        stages["azure_queue"] = {"status": "requires_local_pinned_azure_trace"}
    else:
        score("azure_queue", "study.py", ("results.json",),
              "--trace", azure, "--out", output / "azure_queue" / "results.json")
    return stages


def historical(work, output, run_earlier):
    stages = {}
    for name, script in (("depth", "reproduce_depth.py"), ("earlier", "reproduce.py")):
        if name == "earlier" and not run_earlier:
            continue
        destination = output / name
        start = perf_counter()
        run(work, script, "--out", destination, stage_log=output / f"{name}.log")
        manifest = json.loads((destination / "verification.json").read_bytes())
        counts = ({label: metrics["artifact_count"] for label, metrics in manifest["stages"].items()}
                  if name == "depth" else {"earlier_outputs": len(manifest["sha256_outputs"])})
        stages[name] = {"status": "matched", "seconds": round(perf_counter() - start, 3),
                        "outputs_by_stage": counts, "input_hash_count": manifest.get("input_artifact_count")}
    return stages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New output directory outside the evidence trees")
    parser.add_argument("--sdsc", type=Path, help="Local copy of the pinned SDSC trace")
    parser.add_argument("--hpc2n", type=Path, help="Local copy of the pinned HPC2N trace")
    parser.add_argument("--azure", type=Path, help="Local copy of the pinned Azure LLM inference trace")
    parser.add_argument("--earlier", action="store_true", help="Also run the earlier 20-output simulation and model replay")
    args = parser.parse_args()
    output = args.out.resolve()
    if output.exists() or any(output.is_relative_to(ROOT / name) for name in
                              ("core", "deepseek_experiment", "depth_study", "research_followup", "verification")):
        parser.error("Choose a new output directory outside the evidence trees")
    if (args.sdsc is None) != (args.hpc2n is None):
        parser.error("Pass both local trace files, or neither")
    traces = tuple(path.resolve(strict=True) if path else None for path in (args.sdsc, args.hpc2n, args.azure))
    output.mkdir(parents=True)
    bundle = check_bundle(ROOT)
    start = perf_counter()
    with TemporaryDirectory(prefix="7506-verification-") as scratch:
        working = Path(scratch).resolve()
        snapshot(working)
        stages = followup(working, output, *traces)
        history = historical(working, output, args.earlier)
    import numpy
    import scipy
    report = {
        "finished_utc": datetime.now(timezone.utc).isoformat(),
        "python": sys.version.split()[0], "numpy": numpy.__version__, "scipy": scipy.__version__,
        "seconds": round(perf_counter() - start, 3), "bundle_inventory": bundle, "followup": stages,
        "historical": history,
        "comparison": "Canonical JSON, decompressed LF-normalized gzip contents and LF-normalized text",
        "scope": "Offline re-scoring; no model requests or native recapture",
    }
    (output / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
