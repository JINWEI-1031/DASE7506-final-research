"""Score frozen model outputs and strong rules on paired, equally cached contracts."""

import argparse
import gzip
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from statistics import fmean

from inputs import BASELINE, HERE, datasets, jsonl, load_frozen
from cache_audit import VersionPushRun
from language import Parser, request_key
from run import REGIMES, bootstrap, csv_rows
from scoring import independent_score, offline_bound

POLICIES = ("targeted", "local_rebid")
FIELDS = ("values", "max_transfer", "keep", "expiry")
MEASURES = (
    "net_value", "gross_value", "handoff_cost", "messages", "all_messages", "bytes", "ledger_cost",
    "net_less_all_communication_cost", "offline_gap", "gain_over_initial_allocation", "moves",
    "transfer_orders", "accepted_orders", "rejected_transfers", "locked_attempts", "locked_moves",
    "cache_pushes", "gate_skips", "budget_blocks",
)


def parse_metrics(parser, contract, notice):
    key = request_key(notice.text, len(contract.starts))
    parsed = parser.parse(notice.text, len(contract.starts), contract.cap)
    raw = parser.records[key] if parser.backend == "replay" else {}
    row = {"request_sha256": key, "valid_schema": int(parsed.quote is not None),
           "exact": int(parsed.quote == notice.truth), "error": parsed.error,
           "request_error": raw.get("request_error", ""), "finish_reason": raw.get("finish_reason", ""),
           "input_tokens": parsed.input_tokens, "output_tokens": parsed.output_tokens}
    for field in FIELDS:
        actual = getattr(parsed.quote, field, None)
        truth = getattr(notice.truth, field)
        row[f"truth_{field}"] = truth
        row[f"parsed_{field}"] = actual
        row[f"exact_{field}"] = int(actual == truth)
    for index, value in enumerate(notice.truth.values):
        row[f"exact_s{index + 1}"] = int(parsed.quote is not None and parsed.quote.values[index] == value)
    return row


def parsing_summary(rows):
    exact_fields = ("valid_schema", "exact", *(f"exact_{field}" for field in FIELDS),
                    *(f"exact_s{i}" for i in range(1, 5)))
    unique = {row["request_sha256"]: row for row in rows}
    return {
        scope: {"n": len(subset), **{field: sum(r[field] for r in subset) for field in exact_fields},
                "request_errors": sum(bool(r["request_error"]) for r in subset),
                "length_finishes": sum(r["finish_reason"] == "length" for r in subset),
                "exact_slot_values": sum(sum(r[f"exact_s{i}"] for i in range(1, 5)) for r in subset),
                "slot_values": 4 * len(subset)}
        for scope, subset in (("instances", rows), ("unique", list(unique.values())))
    }


def run_contract(contract, regime, policy, parser, bound):
    budget = REGIMES[regime]
    engine = VersionPushRun(contract, policy, parser, budget)
    actual = engine.run()
    view = independent_score(contract, engine.trace, budget)
    if (view["assignment"] != "".join(actual.assignments) or view["net_value"] > bound
            or view["net_value"] != sum(actual.utility.values()) - actual.move_cost
            or view["messages"] != engine.messages or view["bytes"] != engine.bytes
            or view["moves"] != actual.moves or view["idle_slots"] != actual.idle
            or view["rejected_transfers"] != engine.rejected):
        raise AssertionError(f"Independent scoring mismatch: {contract.name}, {regime}, {policy}")
    del view["wire_by_party"]
    accepted = sum(event["event"] == "commit" and event["accepted"] for event in engine.trace)
    sends = [event["kind"] for event in engine.trace if event["event"] == "send"]
    if sends.count("transfer_order") != accepted + view["rejected_transfers"]:
        raise AssertionError(f"Unscored transfer order: {contract.name}, {regime}, {policy}")
    return {
        **view,
        "offline_upper_bound": bound,
        "offline_gap": bound - view["net_value"],
        "net_less_all_communication_cost": view["net_value"] - view["cost_with_public_notices"],
        "gain_over_initial_allocation": view["net_value"] - view["baseline_A"] - view["baseline_B"],
        "transfer_orders": sends.count("transfer_order"),
        "accepted_orders": accepted,
        "cache_pushes": sends.count("cache_push"),
        "gate_skips": engine.gate_skips,
        "budget_blocks": engine.denied_packets,
        "cache_hits": engine.cache_hits,
    }, engine.trace


def paired(candidate, reference, label, split, regime):
    left = {r["case"]: r for r in candidate}
    right = {r["case"]: r for r in reference}
    if left.keys() != right.keys():
        raise ValueError("Paired contract sets differ")
    cases = []
    for name, a in left.items():
        b = right[name]
        cases.append({"split": split, "regime": regime, "comparison": label, "case": name,
                      "family": a["family"], **{f"delta_{key}": a[key] - b[key] for key in MEASURES}})
    totals = {"split": split, "regime": regime, "comparison": label, "n": len(cases)}
    for measure in ("net_value", "messages"):
        field = f"delta_{measure}"
        groups = defaultdict(list)
        for row in cases:
            groups[row["family"]].append(row[field])
        totals[field], totals[f"lower95_{measure}"], totals[f"upper95_{measure}"] = bootstrap(groups)
    deltas = [(r["delta_net_value"], r["delta_messages"]) for r in cases]
    totals.update({
        "pareto_improvements": sum(v >= 0 and m <= 0 and (v, m) != (0, 0) for v, m in deltas),
        "pareto_losses": sum(v <= 0 and m >= 0 and (v, m) != (0, 0) for v, m in deltas),
        "exact_ties": sum((v, m) == (0, 0) for v, m in deltas),
        "tradeoffs": sum(v * m > 0 for v, m in deltas),
        "value_loss_cases": sum(v < 0 for v, _ in deltas),
        "value_loss_units_total": sum(v for v, _ in deltas if v < 0),
    })
    return cases, totals


def evaluate(output, replays, splits):
    _, frozen = load_frozen(check_scoring_sources=True)
    inputs = {r["request_sha256"]: r for r in frozen}
    parsers = {"rules": Parser()}
    for label, path in replays.items():
        rows = jsonl(path)
        keys = {row["request_sha256"] for row in rows}
        expected = {k for k, row in inputs.items() if row["split_first_seen"] in splits}
        if len(keys) != len(rows) or not expected.issubset(keys) or not keys.issubset(inputs):
            raise ValueError(f"{label} lacks a complete, unique replay for {splits}")
        if any((r["notice"], r["split_first_seen"]) !=
               (inputs[r["request_sha256"]]["notice"], inputs[r["request_sha256"]]["split_first_seen"]) for r in rows):
            raise ValueError(f"{label} replay prompts differ from the freeze")
        parsers[label] = Parser("replay", replay=path)
    parsing, policy_rows, means, by_case, paired_totals = [], [], [], [], []
    extraction = {}
    output.mkdir(parents=True, exist_ok=True)
    # Freeze the compressed archive timestamp so independent replays produce identical bytes.
    with (output / "traces.jsonl.gz").open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as traces:
        for split, contracts in datasets().items():
            if split not in splits:
                continue
            extraction[split] = {}
            bounds = {contract.name: offline_bound(contract) for contract in contracts}
            groups = defaultdict(list)
            for label, parser in parsers.items():
                split_parses = []
                for contract in contracts:
                    for notice in contract.notices:
                        split_parses.append({
                            "split": split, "backend": label, "case": contract.name, "family": contract.family,
                            "tick": notice.tick, "user": notice.user, "revision": notice.revision,
                            **parse_metrics(parser, contract, notice),
                        })
                    for regime in REGIMES:
                        for policy in POLICIES:
                            values, trace = run_contract(contract, regime, policy, parser, bounds[contract.name])
                            metadata = {"split": split, "backend": label, "case": contract.name,
                                        "family": contract.family, "regime": regime, "policy": policy}
                            row = {**metadata, **values}
                            policy_rows.append(row)
                            groups[label, regime, policy].append(row)
                            evidence = {**metadata, "budgets": asdict(REGIMES[regime]), "events": trace}
                            traces.write((json.dumps(evidence, separators=(",", ":")) + "\n").encode("utf-8"))
                parsing.extend(split_parses)
                extraction[split][label] = parsing_summary(split_parses)
            for (label, regime, policy), rows in groups.items():
                means.append({"split": split, "backend": label, "regime": regime, "policy": policy,
                              "n": len(rows), **{key: fmean(r[key] for r in rows) for key in MEASURES}})
            for regime in REGIMES:
                contrasts = [(f"{label}:targeted-local_rebid", groups[label, regime, "targeted"],
                              groups[label, regime, "local_rebid"]) for label in parsers]
                earlier = ["rules"]
                for label in replays:
                    for reference in earlier:
                        for policy in POLICIES:
                            contrasts.append((f"{label}-{reference}:{policy}", groups[label, regime, policy],
                                              groups[reference, regime, policy]))
                    earlier.append(label)
                for label, candidate, reference in contrasts:
                    values, summary = paired(candidate, reference, label, split, regime)
                    by_case.extend(values)
                    paired_totals.append(summary)
    for filename, rows in (("parsing.csv", parsing), ("cases.csv", policy_rows), ("means.csv", means),
                           ("paired_by_case.csv", by_case), ("paired_summary.csv", paired_totals)):
        csv_rows(output / filename, rows)
    summary = {"extraction": extraction, "means": means, "paired": paired_totals}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Independently scored {len(policy_rows)} traces and {len(parsing)} notice instances in {output}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HERE / "results")
    cli.add_argument("--model-replay", type=Path, default=HERE / "results" / "qwen25_15b_cpu_replay.jsonl")
    cli.add_argument("--model-label", default="qwen_15b")
    cli.add_argument("--extra-replay", action="append", default=[], metavar="LABEL=PATH")
    cli.add_argument("--split", choices=("all", "dev", "holdout"), default="all")
    cli.add_argument("--baseline-only", action="store_true")
    opts = cli.parse_args()
    if opts.model_label in ("rules", "qwen_05b"):
        cli.error("Model label collides with a control")
    inputs_by_model = {"qwen_05b": BASELINE}
    if not opts.baseline_only:
        inputs_by_model[opts.model_label] = opts.model_replay
    for entry in opts.extra_replay:
        label, separator, path = entry.partition("=")
        if not separator or not label or not path or label in {"rules", *inputs_by_model}:
            cli.error(f"Provide a unique replay label and path, received {entry!r}")
        inputs_by_model[label] = Path(path)
    evaluate(opts.out, inputs_by_model, ("dev", "holdout") if opts.split == "all" else (opts.split,))
