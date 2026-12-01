"""Paired outcomes and matched-marginal synthetic transport environments."""

from dataclasses import asdict, dataclass
from itertools import product
from pathlib import Path
from random import Random
import math
import sys

ARCHIVE = Path(__file__).resolve().parents[2] / "deepseek_experiment"
sys.path.insert(0, str(ARCHIVE))
from evaluate import point_options  # noqa: E402
from simulator import execute  # noqa: E402
from study import ARMS, CONTRACTS, TRANSPORT, make_observation, task_from_options  # noqa: E402

SHAPE = (2, 2, 3, 3)
CELLS = tuple(product(*(range(n) for n in SHAPE)))
UNIFORM = (1 / len(CELLS),) * len(CELLS)
PROFILES = tuple(product(ARMS, TRANSPORT, CONTRACTS))
SITES = (0, 1)
DIRECTIONS = ((1, -1, -1, 1), (1, 1, 1, -1))
SPLITS = {"train": tuple(range(75110000, 75110064)),
          "validation": tuple(range(75111000, 75111032)),
          "test": tuple(range(75112000, 75112080))}
WORLDS = {"stable": (.65, False), "independent": (0., False),
          "weak": (.20, False), "swapped": (.65, True)}
PRICES = (.05, .35, 2., 10.)
PRIMARY = .35
BYTE_PRICE = .001


def utility(result, price=PRIMARY):
    return result["gain"] - price * result["total_packets"] - BYTE_PRICE * result["bytes"]


def difference(rescue, obs, price=PRIMARY):
    multiplier = obs["gross_value"] - obs["exercise_cost"] - price - 64 * BYTE_PRICE
    transfer = (2 * price + 160 * BYTE_PRICE if obs["seat"] == "receiver"
                else price + 120 * BYTE_PRICE)
    return multiplier * rescue - transfer


def forecast(observation):
    f = observation["forecast"]
    return (
        tuple(sorted(f["fallback_quote_delay"])), tuple(sorted(f["immediate_quote_delay"])),
        tuple(sorted(f["authorization"], key=lambda a: (-1,) if a is None else (a[1], a[0], a[2]))),
        tuple(sorted(f["revision_tick"], key=lambda r: math.inf if r is None else r)),
    )


def outcomes(obs, options, trace=False):
    task = task_from_options("P0", obs, options)
    wait = execute(task, "skip", trace=trace)
    early = execute(task, ARMS[obs["seat"]], trace=trace)
    rescue = int(early["finished"] is not None) - int(wait["finished"] is not None)
    assert rescue in (0, 1)
    assert math.isclose(utility(early) - utility(wait), difference(rescue, obs), abs_tol=1e-10)
    return wait, early, rescue


def projected_cell(index, site):
    return tuple(rank if sign == 1 else size - 1 - rank
                 for size, sign in zip(SHAPE, DIRECTIONS[site])
                 for rank in (index * size // 6,))


def world_distribution(world, site):
    strength, swapped = WORLDS[world]
    associations = [projected_cell(index, site ^ swapped) for index in range(6)]
    return tuple((1 - strength) / len(CELLS) + strength * associations.count(cell) / 6
                 for cell in CELLS)


def compatible_indices(entries, options):
    """An actual timing log cannot distinguish duplicate forecast entries."""
    return tuple(i for i, cell in enumerate(CELLS)
                 if all(values[k] == event for values, k, event in zip(entries, cell, options)))


@dataclass
class Scenario:
    cluster: int
    site: int
    transport: str
    profile: str
    observation: dict
    entries: tuple
    bitmap: tuple
    point: int
    case: str
    jitter: float
    switch_draw: float
    common_rank: int
    independent_cell: tuple

    def observe(self, world):
        strength, swapped = WORLDS[world]
        strength = strength + self.jitter if strength else 0
        cell = (projected_cell(self.common_rank, self.site ^ swapped)
                if self.switch_draw < strength else self.independent_cell)
        return tuple(values[k] for values, k in zip(self.entries, cell))


def scenarios(split):
    for seed in SPLITS[split]:
        rng = Random(seed)
        jitter = rng.uniform(-.15, .15)
        for site, (seat, transport, profile) in product(SITES, PROFILES):
            obs = make_observation(seat, transport, profile, rng)
            entries = forecast(obs)
            bitmap = {}
            for options in product(*entries):
                key = tuple(tuple(x) if isinstance(x, list) else x for x in options)
                if key not in bitmap:
                    bitmap[key] = outcomes(obs, options)[2]
            choices = (tuple(tuple(x) if isinstance(x, list) else x for x in option)
                       for option in product(*entries))
            point = outcomes(obs, point_options(obs))[2]
            index = PROFILES.index((seat, transport, profile))
            yield Scenario(seed, site, transport, profile, obs, entries,
                           tuple(bitmap[key] for key in choices), point, f"{seed}-{site}-{index:02d}",
                           jitter, rng.random(), rng.randrange(6), tuple(rng.randrange(k) for k in SHAPE))


def witness():
    obs = {
        "seat": "owner", "fallback_query_tick": 6, "receiver_has_current_quote": False,
        "work_ticks": 1, "horizon": 10, "gross_value": 3, "exercise_cost": 1,
        "forecast": {"fallback_quote_delay": [2], "immediate_quote_delay": [2, 6],
                     "authorization": [[1, 4, 1], [1, 10, 1]], "revision_tick": [None]},
    }
    pairs = []
    for options in product(*forecast(obs)):
        wait, early, rescue = outcomes(obs, options, trace=True)
        pairs.append({"task": asdict(task_from_options("P0", obs, options)), "rescue": rescue,
                      "delta": utility(early) - utility(wait), "wait": wait, "early": early})
    masses = {"aligned": (.5, 0, 0, .5), "independent": (.25,) * 4, "anti_aligned": (0, .5, .5, 0)}
    scores = {world: math.fsum(p * row["delta"] for p, row in zip(weights, pairs))
              for world, weights in masses.items()}
    assert [round(score, 4) for score in scores.values()] == [.323, -.0735, -.470]
    return {"observation": obs, "masses_in_pair_order": masses, "net_delta": scores,
            "sharp_rescue_bounds": [0., .5], "sharp_net_bounds": [scores["anti_aligned"], scores["aligned"]],
            "bounds_derivation": "The four masses must be x, .5-x, .5-x, x for 0 <= x <= .5.", "pairs": pairs}
