"""Freeze before first evaluation, then run/reproduce offline."""
import argparse
import csv
import gzip
import hashlib
import io
import json
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from random import Random

from model import ARMS, SEEDS, cases, execute
from oracle import check

HERE = Path(__file__).resolve().parent
LOCK = HERE / "freeze.json"
PRICE = (0.05, 0.35, 2, 10)
BYTE_PRICE = 0.001
BOOTSTRAP_SEED = 528103
BOOTSTRAP_N = 4000
FILES = ("PLAN.md", "model.py", "oracle.py", "run.py")
WITNESSES = (
    "F5E1D5V10C0R-1", "F1E1D5V10C0R-1", "F5E5D5V10C0R-1",
    "F5E1D11V10C0R-1", "F5E1D5V0C0R-1", "F5E1D5V10C1R-1",
    "F5E1D5V10C0R2", "F1D6W1", "F1D5W1", "F1D6W2", "F1D7W2",
)


def lock_state():
    return {
        "sha256_inputs": {
            name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in FILES
        },
        "seeds": list(SEEDS),
        "bootstrap_seed": BOOTSTRAP_SEED,
        "bootstrap_draws": BOOTSTRAP_N,
        "packet_prices": list(PRICE),
        "byte_price": BYTE_PRICE,
    }


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def per_task_metrics(result):
    skip, ask, push = [result[arm] for arm in ARMS]
    a = ask["gain"] - skip["gain"]
    p = push["gain"] - skip["gain"]
    assert a >= 0 and p >= 0
    assert all(r["packets"]["auth"] == skip["packets"]["auth"] for r in (ask, push))
    assert all(r["packets"]["revise"] == skip["packets"]["revise"] for r in (ask, push))
    assert ask["packets"]["query"] == skip["packets"]["query"] + 1
    assert push["packets"]["query"] == skip["packets"]["query"]
    assert ask["packets"]["quote"] == push["packets"]["quote"] == skip["packets"]["quote"] + 1
    ret = {
        "omit_loss": int(a > 0),
        "omit_loss_value": a,
        "omit_later_same_gain": int(a == 0 and ask["finished"] != skip["finished"]),
        "push_rescued": int(a > 0 and p >= a),
        "push_beneficial_when_ask_neutral": int(a == 0 and p > 0),
        "push_gain": p,
        "ask_extra_packets": ask["total_packets"] - skip["total_packets"],
        "push_extra_packets": push["total_packets"] - skip["total_packets"],
        "ask_extra_bytes": ask["bytes"] - skip["bytes"],
        "push_extra_bytes": push["bytes"] - skip["bytes"],
    }
    for arm, gain in (("ask", a), ("push", p)):
        packets = ret[f"{arm}_extra_packets"]
        wire_bytes = ret[f"{arm}_extra_bytes"]
        for price in PRICE:
            net = gain - price * packets
            ret[f"{arm}_net_at_{price}"] = net
            ret[f"{arm}_profitable_at_{price}"] = int(net > 0)
            ret[f"{arm}_unprofitable_at_{price}"] = int(net < 0)
        ret[f"{arm}_net_at_byte_price"] = gain - BYTE_PRICE * wire_bytes
    return ret


def pool(stats):
    total = len(stats)
    ret = {f"{key}_mean": sum(s[key] for s in stats) / total for key in stats[0]}
    amt = sum(s["omit_loss"] for s in stats)
    ret["push_full_rescue_given_omit_loss"] = (
        sum(s["push_rescued"] for s in stats) / amt if amt else None
    )
    for arm, key in (("ask", "omit_loss_value"), ("push", "push_gain")):
        ret[f"{arm}_break_even_packet_price"] = ret[f"{key}_mean"] / ret[f"{arm}_extra_packets_mean"]
        ret[f"{arm}_break_even_byte_price"] = ret[f"{key}_mean"] / ret[f"{arm}_extra_bytes_mean"]
    return ret


def bootstrap(groups):
    keys = (
        "omit_loss_mean", "omit_loss_value_mean", "push_gain_mean",
        "push_full_rescue_given_omit_loss",
        "ask_net_at_0.05_mean", "push_net_at_0.05_mean",
        "ask_net_at_0.35_mean", "push_net_at_0.35_mean",
        "ask_net_at_2_mean", "push_net_at_2_mean",
        "ask_net_at_10_mean", "push_net_at_10_mean",
        "ask_break_even_packet_price", "push_break_even_packet_price",
    )
    rng = Random(BOOTSTRAP_SEED)
    ordered = [pool(groups[seed]) for seed in SEEDS]
    values = {key: [] for key in keys}
    n = len(ordered)
    for _ in range(BOOTSTRAP_N):
        sampled = rng.choices(ordered, k=n)
        for key in keys:
            if key == "push_full_rescue_given_omit_loss":
                denominator = sum(s["omit_loss_mean"] for s in sampled)
                value = sum(s["push_rescued_mean"] for s in sampled) / denominator
            elif key.endswith("_break_even_packet_price"):
                arm = key.split("_")[0]
                gain = "omit_loss_value_mean" if arm == "ask" else "push_gain_mean"
                value = sum(s[gain] for s in sampled) / sum(
                    s[f"{arm}_extra_packets_mean"] for s in sampled
                )
            else:
                value = sum(s[key] for s in sampled) / n
            values[key].append(value)
    order = (int(0.025 * BOOTSTRAP_N), int(0.975 * BOOTSTRAP_N) - 1)
    return {key: [sorted(xs)[i] for i in order] for key, xs in values.items()}


def run(out):
    if not LOCK.exists() or json.loads(LOCK.read_text(encoding="utf-8")) != lock_state():
        raise SystemExit("No valid frozen design. Stop before generating/evaluating.")
    out.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    traces = {}
    summaries = defaultdict(list)
    losses_by_condition = defaultdict(lambda: [0, 0, 0, 0])
    checked = 0
    natural_witnesses = set()

    with (out / "pairs.csv.gz").open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as stream:
                writer = None
                for task in cases():
                    result = {arm: execute(task, arm) for arm in ARMS}
                    for arm, r in result.items():
                        comparison = (r["finished"], r["gain"], r["total_packets"], r["bytes"])
                        expected = check(task, arm)
                        if comparison != expected:
                            raise ValueError((asdict(task), arm, comparison, expected))
                        checked += 1
                    metrics = per_task_metrics(result)
                    design = {-1: "cross", -2: "boundary"}.get(task.cluster, "asynchronous")
                    summaries[design].append(metrics)
                    witnesses = task.case in WITNESSES and design != "asynchronous"
                    if design == "asynchronous":
                        groups[task.cluster].append(metrics)
                        filters = {
                            "early_use_rescued": metrics["push_rescued"],
                            "early_use_failed_repair": metrics["omit_loss"] and not metrics["push_rescued"],
                            "push_only": metrics["push_beneficial_when_ask_neutral"],
                            "no_gain_positive_cost": not metrics["omit_loss"] and not metrics["push_gain"],
                        }
                        matches = {k for k, met in filters.items() if met and k not in natural_witnesses}
                        if matches:
                            natural_witnesses.update(matches)
                            witnesses = True
                        condition = (
                            "primed" if task.primed else "cold",
                            "revision" if task.revision >= 0 else "fixed",
                            "positive" if task.value > task.exercise else "nonpositive",
                            "visible" if 0 <= task.notice <= min(task.closes, task.horizon)
                            else "invisible",
                        )
                        tally = losses_by_condition[condition]
                        tally[0] += 1
                        tally[1] += metrics["omit_loss"]
                        tally[2] += metrics["push_rescued"]
                        tally[3] += metrics["push_beneficial_when_ask_neutral"]
                    else:
                        matches = set()
                    if witnesses:
                        traces[design + "/" + task.case] = {
                            "selection": sorted(matches), "task": asdict(task),
                            "trajectories": {arm: execute(task, arm, trace=True) for arm in ARMS},
                        }
                    row = {"design": design, **asdict(task)}
                    for arm in ARMS:
                        r = result[arm]
                        for k in ("value", "exercise", "gain", "finished", "total_packets", "bytes"):
                            row[arm + "_" + k] = r[k]
                    row.update(metrics)
                    if writer is None:
                        writer = csv.DictWriter(stream, row.keys(), lineterminator="\n")
                        writer.writeheader()
                    writer.writerow(row)

    total = {
        design: {
            "cases": len(sample),
            "counts": {key: sum(row[key] for row in sample) for key in
                       ("omit_loss", "omit_later_same_gain", "push_rescued",
                        "push_beneficial_when_ask_neutral")},
            **pool(sample),
        }
        for design, sample in summaries.items()
    }
    total["asynchronous"]["interval_95"] = bootstrap(groups)
    total["asynchronous"]["clusters"] = len(groups)
    total["asynchronous"]["cross_tab"] = [
        {"conditions": list(condition), "cases": tally[0], "omit_loss": tally[1],
         "push_rescued": tally[2], "push_only": tally[3]}
        for condition, tally in sorted(losses_by_condition.items())
    ]
    save_json(out / "summary.json", {
        "checked_trajectories": checked, "analytic_mismatches": 0, "designs": total,
    })
    save_json(out / "witnesses.json", traces)
    products = ("pairs.csv.gz", "summary.json", "witnesses.json")
    save_json(out / "manifest.json", {
        "frozen_source": json.loads(LOCK.read_text(encoding="utf-8")),
        "sha256_outputs": {name: hashlib.sha256((out / name).read_bytes()).hexdigest()
                           for name in products},
    })
    print(f"{checked} analytically checked trajectories; {len(traces)} traced witnesses")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("freeze", "evaluate"))
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args()
    if args.command == "freeze":
        if LOCK.exists():
            raise SystemExit("Frozen design already exists.")
        save_json(LOCK, lock_state())
        print(LOCK)
    else:
        run(args.out)


if __name__ == "__main__":
    main()
