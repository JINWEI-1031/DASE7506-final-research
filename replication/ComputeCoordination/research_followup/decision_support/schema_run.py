"""Run the same decision-support prompt arms with strict legal-action schema."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile

from run import HERE, MODEL, MODES, baseline, capture_index, collect, load_bank


def schema_bank():
    bank, inputs = load_bank()
    for row in bank.values():
        for mode, plain in list(row["bodies"].items()):
            body = deepcopy(plain)
            body["response_format"] = baseline.action_schema(row["bodies"]["baseline"]["messages"])
            row["bodies"][mode] = body
    return bank, inputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modes", choices=MODES, nargs="+", default=MODES)
    parser.add_argument("--threads", type=int, default=3)
    parser.add_argument("--port", type=int, default=18770)
    parser.add_argument("--output", type=Path, default=HERE / "schema_results")
    args = parser.parse_args()
    if args.threads < 1 or not 1024 <= args.port <= 65535:
        raise ValueError("Choose a positive thread count and nonprivileged port")
    bank, inputs = schema_bank()
    if baseline.sha256(baseline.WEIGHTS) != baseline.WEIGHTS_SHA256:
        raise ValueError("Qwen2.5 weights checksum does not match the frozen checkpoint")
    command = [str(baseline.SERVER), "--model", str(baseline.WEIGHTS), "--alias", MODEL,
               "--host", "127.0.0.1", "--port", str(args.port), "--n-gpu-layers", "0",
               "--threads", str(args.threads), "--threads-batch", str(args.threads),
               "--parallel", "1", "--ctx-size", str(baseline.CONTEXT), "--no-context-shift", "--no-warmup"]
    version = subprocess.run([str(baseline.SERVER), "--version"], capture_output=True, check=True, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW).stderr.strip()
    configuration = {
        "command": [str(baseline.SERVER.relative_to(baseline.ROOT)), "--model",
                    str(baseline.WEIGHTS.relative_to(baseline.ROOT)), *command[3:]],
        "llama_cpp_version": version,
        "weights_sha256": baseline.WEIGHTS_SHA256, "server_executable_sha256": baseline.sha256(baseline.SERVER),
        "input_sha256": {path.name: baseline.sha256(path) for path in inputs},
        "scripts_sha256": {path.name: baseline.sha256(path) for path in (Path(__file__), HERE / "run.py")},
        "planned_count_per_mode": len(bank),
        "seed": baseline.SEED, "temperature": 0, "max_tokens": 96, "service_cost": 0,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    manifest_path = args.output / "capture_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_bytes())
        if manifest["configuration"] != configuration:
            raise ValueError("Resume requires same schema capture configuration; choose fresh output")
    else:
        manifest = {"configuration": configuration, "attempts": [], "outputs": {}}
    attempt = {"started_at_utc": baseline.now(), "modes": list(args.modes)}
    manifest["attempts"].append(attempt)
    baseline.write_json(manifest_path, manifest)
    url = f"http://127.0.0.1:{args.port}"
    with tempfile.TemporaryDirectory(prefix="decision-schema-") as work:
        logfile = Path(work) / "server.log"
        with logfile.open("wb") as stream:
            process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                baseline.wait_until_ready(process, url, logfile)
                attempt["server_properties"] = baseline.get_json(url + "/props")
                baseline.write_json(manifest_path, manifest)
                for mode in args.modes:
                    collect(url, bank, args.output, mode)
                    path = args.output / f"raw_{mode}.jsonl"
                    manifest["outputs"][mode] = {"sha256": baseline.sha256(path),
                                                 "records": len(capture_index(path, bank, mode))}
                    baseline.write_json(manifest_path, manifest)
            finally:
                process.terminate()
                process.wait(timeout=15)
    attempt["completed_at_utc"] = baseline.now()
    baseline.write_json(manifest_path, manifest)


if __name__ == "__main__":
    main()
