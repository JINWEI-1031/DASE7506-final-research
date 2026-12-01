"""Measure only routing after scenario enumeration, excluding provider latency."""

from collections import Counter
from itertools import product
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from replay import ambiguity, difference, forecast, outcomes, route, verify


def main():
    cases, _ = verify()
    inputs = []
    for case in cases:
        obs = case["observation"]
        bitmap = tuple(outcomes(obs, options)[2] for options in product(*forecast(obs)))
        inputs.append((obs, bitmap, tuple(difference(bit, obs) for bit in bitmap)))
    ambiguity(inputs[0][1])
    from scipy import __version__ as scipy_version
    from scipy.optimize import linprog  # time solver after dependency import
    assert linprog([1], bounds=(0, 1), options={"threads": 1}).success

    def support_route(record):
        _, _, deltas = record
        return route(min(deltas), max(deltas))

    def lp_route(record):
        obs, bitmap, _ = record
        lower, upper = sorted(difference(p, obs) for p in ambiguity(bitmap))
        return route(lower, upper)

    def timed(rule, repeats, reset=False):
        readings = []
        for _ in range(5):
            if reset:
                ambiguity.cache_clear()
            start = perf_counter()
            for _ in range(repeats):
                choices = [rule(record) for record in inputs]
            readings.append((perf_counter() - start) / repeats)
        return {"seconds_per_144": readings, "median_seconds": median(readings),
                "routing": dict(Counter(choices))}

    results = {"scipy_version": scipy_version, "distinct_bitmaps": len({b for _, b, _ in inputs}),
               "support": timed(support_route, 1000), "lp_cold_per_batch": timed(lp_route, 1, reset=True),
               "lp_warm": timed(lp_route, 1000)}
    path = Path(__file__).resolve().parent / "results" / "timing.json"
    path.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
