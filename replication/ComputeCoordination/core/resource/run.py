"""Run paired allocation experiments, save audit traces, and verify their replay."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import statistics
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from language import Parser, Quote, request_key
from scenarios import cases
from scoring import independent_score, offline_bound
from simulation import Budget, Case, Notice, POLICIES, Run


REGIMES = {
    "low": Budget(messages=28, bytes=3000, message_cost=0.05),
    "high": Budget(messages=10, bytes=1200, message_cost=0.35),
    "high_revision_metered": Budget(messages=10, bytes=1200, message_cost=0.35, charge_public_revisions=True),
}
ENDPOINTS = (
    "gross_value", "handoff_cost", "net_value", "messages", "bytes", "rejected_transfers",
    "initial_holder_loss", "locked_moves", "locked_attempts", "moves", "idle_slots", "worst_user_value",
    "ledger_cost", "budget_blocks", "gate_skips", "cache_hits", "stale_rounds", "value_A", "value_B",
    "public_notices", "public_bytes", "all_messages", "cost_with_public_notices",
)


def jsonl(path):
    with path.open(encoding="utf-8") as source:
        yield from (json.loads(line) for line in source if line.strip())


def read_cases(path):
    for row in jsonl(path):
        notices = []
        for notice in row.pop("notices"):
            truth = notice.pop("truth")
            truth["values"] = tuple(truth["values"])
            notices.append(Notice(**notice, truth=Quote(**truth)))
        for name in ("starts", "initial_owners", "costs"):
            row[name] = tuple(row[name])
        yield Case(**row, notices=tuple(notices))


def sha(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def freeze_manifest(path, dataset):
    here = Path(__file__).resolve().parent
    sources = ("PLAN.md", "language.py", "simulation.py", "scenarios.py", "scoring.py", "run.py")
    record = {
        "fixture_sha256": sha(dataset),
        "sources": {name: sha(here / name) for name in sources},
        "regimes": {name: asdict(budget) for name, budget in REGIMES.items()},
        "primary_pair": ["targeted", "local_rebid"],
        "primary_endpoint": "net_value",
        "cluster": "family",
    }
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


def require_freeze(path, dataset):
    here = Path(__file__).resolve().parent
    record = json.loads(path.read_text(encoding="utf-8"))
    if sha(dataset) != record["fixture_sha256"]:
        raise ValueError("frozen data differs from manifest")
    for name, digest in record["sources"].items():
        if sha(here / name) != digest:
            raise ValueError(f"frozen source differs from manifest: {name}")


def bootstrap(deltas, seed=7506, resamples=3000):
    family_values = [statistics.fmean(deltas[key]) for key in sorted(deltas)]
    rng = random.Random(seed)
    draws = [statistics.fmean(rng.choices(family_values, k=len(family_values))) for _ in range(resamples)]
    draws.sort()
    return statistics.fmean(family_values), draws[75], draws[2924]


def compare(metrics):
    by_regime = defaultdict(dict)
    for row in metrics:
        by_regime[row["regime"]][row["case"], row["policy"]] = row
    result = []
    for regime, table in sorted(by_regime.items()):
        for policy in POLICIES:
            deltas = {metric: defaultdict(list) for metric in ENDPOINTS}
            wins = losses = ties = tradeoffs = 0
            policy_rows = [row for (_, key), row in table.items() if key == policy]
            base_available = all((row["case"], "local_rebid") in table for row in policy_rows)
            if not policy_rows or not base_available:
                continue
            for row in policy_rows:
                base = table[row["case"], "local_rebid"]
                for endpoint in ENDPOINTS:
                    deltas[endpoint][row["family"]].append(row[endpoint] - base[endpoint])
                value, messages = row["net_value"] - base["net_value"], row["messages"] - base["messages"]
                if value == messages == 0:
                    ties += 1
                elif value >= 0 and messages <= 0:
                    wins += 1
                elif value <= 0 and messages >= 0:
                    losses += 1
                else:
                    tradeoffs += 1
            row = {
                "regime": regime, "policy": policy, "reference": "local_rebid",
                "families": len(deltas["net_value"]), "cases": len(policy_rows),
                "pareto_wins": wins, "pareto_losses": losses, "exact_ties": ties, "tradeoffs": tradeoffs,
            }
            for metric, data in deltas.items():
                row[f"delta_{metric}"], row[f"lower95_{metric}"], row[f"upper95_{metric}"] = bootstrap(data)
            result.append(row)
    return result


def csv_rows(path, rows):
    if rows:
        with path.open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def experiment(dataset, output, parser, policies):
    output.mkdir(parents=True, exist_ok=True)
    metrics = []
    parsing = []
    with (output / "traces.jsonl").open("w", encoding="utf-8", newline="\n") as traces:
        for case in dataset:
            benchmark = offline_bound(case)
            for notice in case.notices:
                decoded = parser.parse(notice.text, len(case.starts), case.cap)
                parsing.append({
                    "case": case.name, "family": case.family, "tick": notice.tick, "user": notice.user,
                    "revision": notice.revision, "request_sha256": request_key(notice.text, len(case.starts)),
                    "valid_schema": int(decoded.quote is not None), "exact": int(decoded.quote == notice.truth),
                    **{f"exact_{field}": int(getattr(decoded.quote, field, None) == getattr(notice.truth, field))
                       for field in ("values", "max_transfer", "keep", "expiry")},
                    "input_tokens": decoded.input_tokens, "output_tokens": decoded.output_tokens,
                })
            for regime, budget in REGIMES.items():
                for policy in policies:
                    run = Run(case, policy, parser, budget)
                    online = run.run()
                    verified = independent_score(case, run.trace, budget)
                    if (verified["assignment"] != "".join(online.assignments)
                            or verified["net_value"] != sum(online.utility.values()) - online.move_cost
                            or verified["idle_slots"] != online.idle or verified["moves"] != online.moves
                            or verified["net_value"] > benchmark or verified["messages"] != run.messages):
                        raise AssertionError(f"evidence mismatch: {case.name}, {regime}, {policy}")
                    traffic = verified.pop("wire_by_party")
                    for party, count in run.totals.items():
                        if (count["messages"] != traffic.get(party, {}).get("messages", 0)
                                or count["bytes"] != traffic.get(party, {}).get("bytes", 0)):
                            raise AssertionError(f"party traffic mismatch: {party}")
                    row = {
                        "case": case.name, "family": case.family, "split": case.split,
                        "regime": regime, "policy": policy, "backend": parser.backend,
                        **verified, "offline_upper_bound": benchmark,
                        "offline_gap": benchmark - verified["net_value"],
                        "budget_blocks": run.denied_packets, "gate_skips": run.gate_skips,
                        "cache_hits": run.cache_hits, "stale_rounds": run.stale_rounds,
                        "latency_ticks": case.latency,
                    }
                    for party, counts in run.totals.items():
                        row.update({f"{party}_{name}": count for name, count in counts.items()})
                    metrics.append(row)
                    record = {"case": case.name, "regime": regime, "policy": policy,
                              "budgets": asdict(budget), "events": run.trace}
                    traces.write(json.dumps(record, separators=(",", ":")) + "\n")
    paired = compare(metrics)
    csv_rows(output / "cases.csv", metrics)
    csv_rows(output / "parsing.csv", parsing)
    csv_rows(output / "paired.csv", paired)
    means = []
    for regime in REGIMES:
        for policy in policies:
            rows = [row for row in metrics if row["regime"] == regime and row["policy"] == policy]
            means.append({"regime": regime, "policy": policy, "cases": len(rows),
                          **{name: statistics.fmean(row[name] for row in rows)
                             for name in (*ENDPOINTS, "offline_upper_bound", "offline_gap")}})
    csv_rows(output / "means.csv", means)
    (output / "summary.json").write_text(json.dumps({"means": means, "paired": paired}, indent=2) + "\n",
                                         encoding="utf-8", newline="\n")
    print(f"Verified {len(metrics)} policies on {len(dataset)} cases ({parser.backend}); files in {output}")


def verify(dataset, output):
    cases_by_name = {case.name: case for case in dataset}
    with (output / "cases.csv").open(encoding="utf-8", newline="") as source:
        rows = {(row["case"], row["regime"], row["policy"]): row for row in csv.DictReader(source)}
    bound = {case.name: offline_bound(case) for case in dataset}
    for trace in jsonl(output / "traces.jsonl"):
        case = cases_by_name[trace["case"]]
        if trace["budgets"] != asdict(REGIMES[trace["regime"]]):
            raise AssertionError("trace budget differs from registered experiment")
        values = independent_score(case, trace["events"], Budget(**trace["budgets"]))
        row = rows.pop((case.name, trace["regime"], trace["policy"]))
        del values["wire_by_party"]
        if any(str(value) != row[key] for key, value in values.items()) or int(row["offline_upper_bound"]) != bound[case.name]:
            raise AssertionError(f"saved metrics differ from independent replay: {case.name}")
    if rows:
        raise AssertionError("missing trace for saved metrics")
    print(f"Independent trace replay verified for {output}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--split", choices=("dev", "holdout"), default="dev")
    cli.add_argument("--data", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--per-family", type=int, default=8)
    cli.add_argument("--backend", choices=("rules", "http", "replay"), default="rules")
    cli.add_argument("--endpoint")
    cli.add_argument("--model")
    cli.add_argument("--replay", type=Path)
    cli.add_argument("--capture", type=Path)
    cli.add_argument("--policies", nargs="+", choices=POLICIES, default=POLICIES)
    cli.add_argument("--freeze", type=Path)
    cli.add_argument("--manifest", type=Path)
    cli.add_argument("--verify-only", action="store_true")
    args = cli.parse_args()
    if args.freeze:
        if not args.data:
            cli.error("--freeze requires --data")
        freeze_manifest(args.freeze, args.data)
        return
    if not args.out:
        cli.error("--out is required")
    dataset = tuple(read_cases(args.data) if args.data else cases(args.split, args.per_family))
    if any(case.split == "holdout" for case in dataset):
        if not args.manifest or not args.data:
            cli.error("held-out experiments require --manifest and --data")
        require_freeze(args.manifest, args.data)
    if args.verify_only:
        verify(dataset, args.out)
    else:
        if args.capture and args.capture.exists():
            cli.error("--capture must be a new file")
        parser = Parser(args.backend, endpoint=args.endpoint, model=args.model,
                        replay=args.replay, capture=args.capture)
        experiment(dataset, args.out, parser, args.policies)


if __name__ == "__main__":
    main()
