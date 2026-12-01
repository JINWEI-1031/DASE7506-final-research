"""Capture decision support and an aggregate-descriptor control on Qwen2.5-1.5B."""

import argparse
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import platform
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
BASELINE_DIR = HERE.parent / "local_qwen_paper"
SPEC = importlib.util.spec_from_file_location("local_qwen_baseline", BASELINE_DIR / "run.py")
baseline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(baseline)
MODES = ("assisted", "format_control")
MODEL = "local-qwen2.5-1.5b-instruct-q4_k_m"
SUFFIX = "\n\nAdditional information:\n"
ASSISTED_TEXT = (
    "r is the probability that acting now produces an extra commit compared with waiting. "
    "Q is the gain from one extra commit, after paying for its commit packet. "
    "C is the cost of the extra packets sent now."
)
CONTROL_TEXT = (
    "r is the number of forecast rows listed in this case. "
    "Q is the sum of the frequency counts shown in the forecast rows. "
    "C is the number of legal actions listed for this case. "
    "These counts describe the format of the data."
)


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()


def signature(value):
    return sha256(encode(value)).hexdigest()


def decimal(value):
    """The frozen bank uses exact probabilities in twentieths and costs in mills."""
    mills = value * 1000
    if mills.denominator != 1:
        raise ValueError(f"Cannot express exactly in mills: {value}")
    number = mills.numerator
    sign = "-" if number < 0 else ""
    integral, remainder = divmod(abs(number), 1000)
    return f"{sign}{integral}.{remainder:03d}"


def sufficient_statistics(snapshot):
    legal = snapshot["legal_actions"]
    if "wait" not in legal or len(legal) != 2:
        raise ValueError(f"Unexpected action menu: {legal}")
    early = next(action for action in legal if action != "wait")
    packet_price = Fraction(str(snapshot["packet_price"]))
    byte_price = Fraction(str(snapshot["byte_price"]))
    exercise_gain = Fraction(str(snapshot["gross_value"])) - Fraction(str(snapshot["exercise_cost"]))
    quote_packets, quote_bytes = {"ask": (2, 160), "push": (1, 120)}[early]

    def can_commit(quote_tick, authorization):
        opens, deadline, notice = authorization
        finish = max(quote_tick, notice, opens) + snapshot["work_ticks"]
        return exercise_gain > 0 and finish <= min(deadline, snapshot["horizon"])

    incremental, total = 0, 0
    fallback = snapshot["fallback_arrival"]
    for immediate, authorization, count in snapshot["forecast"]["rows"]:
        incremental += count * (
            can_commit(min(immediate, fallback), authorization) - can_commit(fallback, authorization)
        )
        total += count
    return early, {
        "r": Fraction(incremental, total),
        "Q": exercise_gain - packet_price - 64 * byte_price,
        "C": quote_packets * packet_price + quote_bytes * byte_price,
    }


def load_bank():
    requests_path, source = baseline.source_requests("main")
    cases_path = baseline.BANK / "cases.jsonl"
    lock_path = baseline.BANK / "lock.json"
    lock = json.loads(lock_path.read_bytes())
    if baseline.sha256(cases_path) != lock["sha256"][cases_path.name]:
        raise ValueError("Frozen casebank checksum changed")
    cases = {
        (case["contract"], corner["arm"]): (case["stratum"], corner)
        for case in baseline.jsonl(cases_path) for corner in case["conditions"]
    }
    bank = {}
    for original in source:
        key = (original["contract"], original["arm"])
        raw_body = original["body"]
        if signature(raw_body) != original["request_sha256"]:
            raise ValueError(f"Invalid request checksum for {key}")
        snapshot = json.loads(raw_body["messages"][1]["content"])
        stratum, corner = cases[key]
        if snapshot != corner["snapshot"]:
            raise ValueError(f"Prompt and case disagree for {key}")
        early, statistics = sufficient_statistics(snapshot)
        gain = statistics["r"] * statistics["Q"] - statistics["C"]
        if gain != Fraction(corner["delta_20mills"], 20000) or not gain:
            raise ValueError(f"Derived exact gain disagrees with archived oracle for {key}")
        if (early if gain > 0 else "wait") != corner["oracle"]:
            raise ValueError(f"Derived optimal action disagrees with archived oracle for {key}")

        descriptions = snapshot["forecast"]["rows"]
        control = {"r": Fraction(len(descriptions)), "Q": Fraction(sum(row[2] for row in descriptions)),
                   "C": Fraction(len(snapshot["legal_actions"]))}
        request = {k: deepcopy(raw_body[k]) for k in ("messages", "temperature", "max_tokens", "response_format")}
        request.update(model=MODEL, seed=baseline.SEED)
        bodies = {"baseline": request}
        for mode, values, prose in (("assisted", statistics, ASSISTED_TEXT),
                                    ("format_control", control, CONTROL_TEXT)):
            body = deepcopy(request)
            data = "\n".join(f"{field} = {decimal(values[field])}" for field in ("r", "Q", "C"))
            body["messages"][1]["content"] += SUFFIX + prose + "\n" + data
            bodies[mode] = body

        bank[key] = {"stratum": stratum, "corner": corner, "source_request_sha256": original["request_sha256"],
                     "early": early, "gain": gain, "bodies": bodies}

    if len(bank) != len(cases):
        raise ValueError("Requests do not cover all cases")
    return bank, (requests_path, cases_path, lock_path)


def capture_index(path, bank, mode):
    index = {}
    for row in baseline.jsonl(path) if path.exists() else []:
        key = (row["contract"], row["arm"])
        source = bank.get(key)
        if (key in index or source is None or row["source_request_sha256"] != source["source_request_sha256"]
                or row["request"] != source["bodies"][mode]):
            raise ValueError(f"Unexpected or duplicate row in {path}: {key}")
        if "request_sha256" in row and row["request_sha256"] != signature(row["request"]):
            raise ValueError(f"Request checksum disagrees in {path}: {key}")
        index[key] = row
    return index


def collect(server_url, bank, output, mode):
    path = output / f"raw_{mode}.jsonl"
    done = capture_index(path, bank, mode)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for number, ((contract, arm), row) in enumerate(bank.items(), 1):
            if (contract, arm) in done:
                continue
            body = row["bodies"][mode]
            response = baseline.get_json(server_url + "/v1/chat/completions", body, timeout=90)
            record = {"contract": contract, "arm": arm, "source_request_sha256": row["source_request_sha256"],
                      "request_sha256": signature(body), "captured_at_utc": baseline.now(),
                      "request": body, "response": response}
            stream.write(encode(record).decode() + "\n")
            stream.flush()
            choice = response.get("choices", [{}])[0]
            print(mode, number, contract, arm, repr(choice.get("message", {}).get("content")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--port", type=int, default=18769)
    parser.add_argument("--output", type=Path, default=HERE / "results")
    args = parser.parse_args()
    if args.threads < 1 or not 1024 <= args.port <= 65535:
        raise ValueError("Choose a positive thread count and nonprivileged port")
    bank, inputs = load_bank()
    if baseline.sha256(baseline.WEIGHTS) != baseline.WEIGHTS_SHA256:
        raise ValueError("Qwen2.5 weights checksum does not match the archived checkpoint")
    args.output.mkdir(parents=True, exist_ok=True)
    command = [str(baseline.SERVER), "--model", str(baseline.WEIGHTS), "--alias", MODEL,
               "--host", "127.0.0.1", "--port", str(args.port), "--n-gpu-layers", "0",
               "--threads", str(args.threads), "--threads-batch", str(args.threads),
               "--parallel", "1", "--ctx-size", str(baseline.CONTEXT), "--no-context-shift", "--no-warmup"]
    server_url = f"http://127.0.0.1:{args.port}"
    manifest_file = args.output / "capture_manifest.json"
    configuration = {
        "machine": platform.platform(), "weights_sha256": baseline.WEIGHTS_SHA256,
        "llama_cpp_version": subprocess.run(
            [str(baseline.SERVER), "--version"], capture_output=True, check=True, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW
        ).stderr.strip(),
        "server_executable_sha256": baseline.sha256(baseline.SERVER),
        "command": [str(baseline.SERVER.relative_to(baseline.ROOT)), "--model",
                    str(baseline.WEIGHTS.relative_to(baseline.ROOT)), *command[3:]],
        "input_sha256": {path.name: baseline.sha256(path) for path in inputs},
        "collection_script_sha256": baseline.sha256(Path(__file__)),
        "planned_count_per_mode": len(bank),
        "seed": baseline.SEED, "temperature": 0, "max_tokens": 96, "service_cost": 0,
    }
    if manifest_file.exists():
        manifest = json.loads(manifest_file.read_bytes())
        if manifest["configuration"] != configuration:
            raise ValueError("Resume requires the same capture configuration; choose a new output directory")
    else:
        manifest = {"configuration": configuration, "attempts": [], "outputs": {}}
    attempt = {"started_at_utc": baseline.now(), "modes": list(args.modes)}
    manifest["attempts"].append(attempt)
    baseline.write_json(manifest_file, manifest)

    with tempfile.TemporaryDirectory(prefix="decision-support-") as tmp:
        server_log = Path(tmp) / "llama-server.log"
        with server_log.open("wb") as stream:
            process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                baseline.wait_until_ready(process, server_url, server_log)
                attempt["server_properties"] = baseline.get_json(server_url + "/props")
                baseline.write_json(manifest_file, manifest)
                for mode in args.modes:
                    collect(server_url, bank, args.output, mode)
                    path = args.output / f"raw_{mode}.jsonl"
                    manifest["outputs"][mode] = {"sha256": baseline.sha256(path),
                                                 "records": len(capture_index(path, bank, mode))}
                    baseline.write_json(manifest_file, manifest)
            finally:
                process.terminate()
                process.wait(timeout=15)
    attempt["completed_at_utc"] = baseline.now()
    baseline.write_json(manifest_file, manifest)


if __name__ == "__main__":
    main()
