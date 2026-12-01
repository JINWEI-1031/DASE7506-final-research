"""Replay one named frozen case with both policies and print private notices and paired traces."""
import argparse
import json
from dataclasses import asdict

from evaluate import DATA, LABELS, POLICIES, REGIMES, Parser, checked_cases, one_cpu, score


def inspect(name, label):
    one_cpu()
    for case in checked_cases(DATA):
        if case.name == name:
            replay = {}
            for policy in POLICIES:
                metrics, trace = score(case, policy, REGIMES[label], Parser())
                replay[policy] = dict(metrics=metrics, events=trace)
            return dict(case=asdict(case), regime=label, policies=replay)
    raise ValueError(f"Unknown contract {name}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case")
    cli.add_argument("--regime", choices=LABELS, default="low")
    args = cli.parse_args()
    print(json.dumps(inspect(args.case, args.regime), indent=2))
