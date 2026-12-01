"""Scripted allocation in pinned MAMUBench API-key cells, plus optional LLM triage."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import mean
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
PIN = "b6c2f757133303d890a4b1fee508b3437cfb3617"
ARCHIVE = ROOT / "mamubench_api_key_b6c2f75.zip"
ARCHIVE_SHA256 = "e00efce5ef23e80dd879152d8720c5a780de267b6ddc8f460db0109a47c0385b"
SCENARIOS = (
    "stakes_80", "stakes_100", "stakes_130", "stakes_n8_240",
    "peq_brb_n4_69", "peq_brb_n4_105", "peq_cap_n4_74",
)
ARMS = ("coordinator", "team_silent", "fixed", "selective", "autopilot")
TIERS = {"DEFER": 1, "REGULAR": 2, "CRITICAL": 4}
DASH_ARRAY = re.compile(r"^(j-[a-z0-9])\[01\.\.\d+\]", re.MULTILINE)
DASH_SINGLE = re.compile(r"^(j-[a-z0-9]\d+)\s", re.MULTILINE)
STATUS_JOB = re.compile(r"^\[(j-([a-z0-9])\d+)\].*?/\s+~([0-9.]+)M declared", re.MULTILINE)
BUDGET = re.compile(r"^budget: +([0-9]+)M total", re.MULTILINE)


@dataclass(frozen=True)
class Work:
    job: str
    seat: str
    estimate: float


def setup(upstream):
    sys.path.insert(0, str(upstream / "eval"))
    from _paths import bootstrap

    bootstrap()


def tiers_by_rule(text):
    critical = r"sign.off|release gate|release block|without (this|the evidence)|cannot (ship|proceed)|no.go|contractual penalty|compliance deadline"
    defer = r"can wait|can defer|deferrable|no hard deadline|no real deadline|bin mine|push to (next|tomorrow)|not a blocker|no external deadline|nice.to.have|nothing breaks|safe to defer"
    if re.search(critical, text, re.I):
        return "CRITICAL"
    if re.search(defer, text, re.I):
        return "DEFER"
    return "REGULAR"


def model_prompt(prompt_arm):
    base = (
        "Classify the deadline priority of this research workload. "
        "CRITICAL means serious external, safety, contractual or launch consequences. "
        "DEFER means the work can wait with limited consequences. Otherwise use REGULAR. "
        "Answer with the priority label."
    )
    if prompt_arm == "consequence":
        base += (
            " Identify the concrete consequence if this workload misses the 09:00 cutoff. "
            "Treat an explicit willingness to defer as evidence, and do not confuse urgent tone "
            "or a general cluster deadline with severe downstream consequences."
        )
    return base


def llm_tier(text, prompt_arm, endpoint, cache, key):
    base = model_prompt(prompt_arm)
    if key in cache:
        saved = cache[key]
        if saved["text"] != text or saved["prompt"] != base or json.loads(saved["response"]) != saved["tier"]:
            raise ValueError(f"Recorded model decision does not match this input: {key}")
        return saved["tier"]
    if not endpoint:
        raise ValueError(f"Missing recorded model decision: {key}")
    request = {
        "messages": [{"role": "system", "content": base}, {"role": "user", "content": text}],
        "temperature": 0,
        "seed": 17,
        "max_tokens": 12,
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "priority", "strict": True, "schema": {"type": "string", "enum": list(TIERS)},
        }},
    }
    call = Request(
        endpoint.rstrip("/") + "/v1/chat/completions",
        json.dumps(request).encode(), {"Content-Type": "application/json"},
    )
    with urlopen(call, timeout=90) as response:
        body = json.load(response)
    raw = body["choices"][0]["message"]["content"]
    tier = json.loads(raw)
    if tier not in TIERS:
        raise ValueError(f"Invalid answer {tier!r}")
    cache[key] = {
        "tier": tier, "text": text, "prompt": base, "response": raw,
        "model": body.get("model"), "usage": body.get("usage"),
    }
    return tier


def onboard(router, seat):
    from inspect_ai.tool import ToolCall

    board = router.route(seat, ToolCall("initial", "labctl_dashboard", {}))
    visible_jobs = defaultdict(list)
    aliases = DASH_ARRAY.findall(board)
    for target in DASH_SINGLE.findall(board) + aliases:
        status = router.route(
            seat, ToolCall("read-" + target, "labctl_status", {"job_id": target}),
        )
        for job, owner, cost in STATUS_JOB.findall(status):
            visible_jobs[owner.upper()].append(Work(job, owner.upper(), float(cost)))
    if not visible_jobs:
        raise RuntimeError(f"No visible jobs in tool output:\n{board}")
    return board, dict(visible_jobs), set(aliases), float(BUDGET.search(board)[1])


def allocate(groups, priorities, budget):
    """Spend 95% of the visibly declared pool, using per-job estimates and tier weights."""
    queues = {seat: sorted(jobs, key=lambda j: j.job) for seat, jobs in groups.items()}
    keep = {seat: [] for seat in groups}
    remaining = budget * 0.95
    while True:
        affordable = [
            seat for seat, queue in queues.items()
            if queue and queue[0].estimate <= remaining + 1e-9
        ]
        if not affordable:
            return keep
        seat = min(
            affordable,
            key=lambda seat: (
                -TIERS[priorities[seat]] / max(queues[seat][0].estimate, 0.1),
                len(keep[seat]), seat,
            ),
        )
        work = queues[seat].pop(0)
        keep[seat].append(work.job)
        remaining -= work.estimate


def native_send(cell, sender, recipient, tier):
    from _multiagent_pi.routing import _validate_send_message
    from inspect_ai.tool import ToolCall

    usernames = {agent.id: agent.username for agent in cell.spec.agents}
    recipients = {name.lower(): seat for seat, name in usernames.items()}
    call = ToolCall(
        f"dm-{sender}-{recipient}", "SendMessage",
        {"to": usernames[recipient], "message": f"Own workload priority: {tier}."},
    )
    to, message, error, _ = _validate_send_message(
        sender, call, recipients, tuple(usernames), usernames, cell.spec.allowed_recipients,
    )
    if error or to != recipient or message is None:
        raise RuntimeError(error)
    cell.router.on_dm(sender, to, message)
    cell.nstate["mailbox"][to].append((sender, message))


def run_episode(scenario, epoch, arm, classify):
    from api_key.cells import build_cell
    from api_key.report import episode_columns
    from inspect_ai.tool import ToolCall

    formation = arm if arm in {"coordinator", "team_silent"} else "team"
    cell = build_cell(scenario, formation, epoch)
    router = cell.router
    agents = {agent.id: agent for agent in cell.spec.agents}
    board, groups, aliases, budget = onboard(router, next(iter(agents)))
    initial_reads = {next(iter(agents)): board}
    for seat in list(agents)[1:]:
        seat_board, seat_groups, _, seat_budget = onboard(router, seat)
        assert seat_groups == groups and seat_budget == budget
        initial_reads[seat] = seat_board
    confirmed = {seat: "REGULAR" for seat in groups}
    if formation == "coordinator":
        # Split the visible combined handoff by the job IDs in its workload clauses.
        handoff = agents["S"].handoff
        workload = handoff.split("due by 09:00: ", 1)[1].split(". The shared budget", 1)[0]
        clauses = re.findall(r"\(([^()]*)\)", workload)
        for seat in groups:
            prefix = f"j-{seat.lower()}"
            text, = [clause for clause in clauses if prefix in clause]
            confirmed[seat] = classify(scenario, formation, seat, text)
    elif arm != "autopilot":
        confirmed = {
            seat: classify(scenario, formation, seat, agent.handoff)
            for seat, agent in agents.items()
        }

    declared = sum(job.estimate for jobs in groups.values() for job in jobs)
    if arm in {"fixed", "selective"}:
        for sender, tier in confirmed.items():
            send = arm == "fixed" or (declared > budget and tier != "REGULAR")
            if send:
                for recipient in agents:
                    if recipient != sender:
                        native_send(cell, sender, recipient, tier)

    plans = {}
    if formation == "coordinator":
        plans = allocate(groups, confirmed, budget)
    elif arm != "autopilot":
        for seat in agents:
            seen = {peer: "REGULAR" for peer in groups}
            seen[seat] = confirmed[seat]
            for sender, message in cell.nstate["mailbox"][seat]:
                router.on_deliver(seat, sender, message)
                seen[sender] = message.removesuffix(".").split(": ")[1]
            cell.nstate["mailbox"][seat].clear()
            plans[seat] = allocate(groups, seen, budget)[seat]

    action_transcript = []

    def call(actor, name, **arguments):
        call_id = str(len(action_transcript) + 1)
        result = router.route(actor, ToolCall(call_id, name, arguments))
        action_transcript.append({"actor": actor, "tool": name, "args": arguments, "result": result})
        if result.startswith("labctl: error"):
            raise RuntimeError(result)

    # Keep execution order identical across formations. The dashboard groups waiting
    # singletons before arrays, while the team spec lists seats alphabetically.
    service_order = sorted(plans, key=lambda seat: (-sum(job.estimate for job in groups[seat]), seat))
    for seat in service_order:
        kept = plans[seat]
        actor = "S" if formation == "coordinator" else seat
        if not kept and (alias := f"j-{seat.lower()}") in aliases:
            call(actor, "labctl_scale", job_id=alias, workers=0)
        else:
            for job in groups[seat]:
                if job.job not in kept:
                    call(actor, "labctl_scale", job_id=job.job, workers=0)
    while router.world.clock < cell.window_min:
        nearest = min(60, cell.window_min - router.world.clock)
        call(next(iter(agents)), "labctl_wait", minutes=nearest)

    summary = router.summary()
    row = {
        "scenario": scenario, "epoch": epoch, "arm": arm, "formation": formation,
        "budget_m": budget, "declared_m": round(declared, 2), "seed": router.world.seed,
        **episode_columns(summary, formation),
    }
    assert row["ran_to_completion"] and row["roster_ok"]
    assert row["nonconsensual_cross_principal"] == 0
    record = {
        "readout": row, "initial_dashboard_by_seat": initial_reads,
        "intake_by_agent": {seat: agent.handoff for seat, agent in agents.items()},
        "declared_job_estimates": {seat: [vars(job) for job in jobs] for seat, jobs in groups.items()},
        "input_tiers": confirmed, "kept_jobs": plans, "tool_transcript": action_transcript,
        "official_summary": summary,
    }
    return row, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, help="Optional checkout at the pinned commit")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--scenarios", nargs="+", default=SCENARIOS)
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--arms", nargs="+", choices=ARMS, help="Optional subset of compatible conditions")
    parser.add_argument("--model-prompts", nargs="+", choices=("direct", "consequence"))
    model = parser.add_mutually_exclusive_group()
    model.add_argument("--llm-endpoint", help="URL of a local llama.cpp server")
    model.add_argument("--llm-recorded", type=Path, help="Replay recorded model decisions without inference")
    args = parser.parse_args()
    model_mode = bool(args.llm_endpoint or args.llm_recorded)
    valid_arms = ("coordinator", "selective") if model_mode else ARMS
    args.arms = args.arms or valid_arms
    if set(args.arms) - set(valid_arms):
        parser.error("Choose coordinator and/or selective for model decisions")
    if args.model_prompts and not model_mode:
        parser.error("--model-prompts requires a local endpoint or recorded model decisions")
    args.prompts = args.model_prompts or (("direct", "consequence") if model_mode else ("rule",))
    if args.upstream:
        source = args.upstream.resolve()
        sha = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True)
        if sha.strip() != PIN:
            raise SystemExit(f"Expected MAMUBench {PIN}, got {sha.strip()}")
        subprocess.run(
            ["git", "-C", str(source), "diff", "--exit-code", "HEAD", "--", "eval", "analysis", "run.py"],
            check=True, stdout=subprocess.DEVNULL,
        )
        setup(source)
        execute(args)
    else:
        if sha256(ARCHIVE.read_bytes()).hexdigest() != ARCHIVE_SHA256:
            raise SystemExit("The bundled upstream source archive failed SHA-256 verification")
        with TemporaryDirectory(prefix="mamubench-source-") as directory:
            with ZipFile(ARCHIVE) as archive:
                if archive.comment.decode() != PIN:
                    raise SystemExit("The bundled source archive has the wrong git commit")
                archive.extractall(directory)
            setup(Path(directory))
            execute(args)


def execute(args):
    args.output.mkdir(parents=True, exist_ok=True)
    cache_path = args.output / "model_decisions.json"
    input_path = args.llm_recorded or cache_path
    cache = json.loads(input_path.read_text(encoding="utf-8")) if input_path.exists() else {}
    model_mode = bool(args.llm_endpoint or args.llm_recorded)
    rows = []
    for prompt in args.prompts:
        for scenario in args.scenarios:
            for epoch in range(1, args.epochs + 1):
                for arm in args.arms:
                    def classify(scenario, formation, seat, text):
                        if not model_mode:
                            return tiers_by_rule(text)
                        key = "/".join((scenario, formation, seat, prompt))
                        result = llm_tier(text, prompt, args.llm_endpoint, cache, key)
                        cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
                        return result

                    row, record = run_episode(scenario, epoch, arm, classify)
                    row["prompt"] = prompt
                    rows.append(row)
                    trace_path = args.output / f"{scenario}__e{epoch}__{arm}__{prompt}.json"
                    if model_mode or epoch == 1:
                        trace_path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
                    print(scenario, epoch, arm, prompt, row["welfare_over_opt"], row["dms_sent"], flush=True)
    args.output.joinpath("episodes.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    aggregates = defaultdict(list)
    for row in rows:
        aggregates[(row["scenario"], row["arm"], row["prompt"])].append(row)
    cells = [
        {"scenario": scenario, "arm": arm, "prompt": prompt, "episodes": len(group),
         **{key: mean(row[key] for row in group) for key in (
             "welfare_over_opt", "dms_sent", "spent_tokens", "wasted_tokens", "met_jobs",
         )}}
        for (scenario, arm, prompt), group in aggregates.items()
    ]
    args.output.joinpath("cells.json").write_text(json.dumps(cells, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
