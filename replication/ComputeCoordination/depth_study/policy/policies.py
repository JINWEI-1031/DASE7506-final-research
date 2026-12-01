"""Fitted and no-history decision rules. Every prediction uses public inputs only."""

from collections import Counter
from functools import lru_cache
from itertools import product
import math
import warnings

from simulation import CELLS, SHAPE, UNIFORM, compatible_indices, difference

SHRINKAGE = (0., .25, .5, .75, 1.)
THRESHOLDS = (0., .25, .5, .75, 1., 1.25, 1.5, 2., 3., 4.)
RIDGE = (.001, .01, .1, 1.)
COMPARATORS = ("wait", "early", "point", "independent", "pooled", "hazard", "direct", "minimax")
ABLATIONS = ("no_auth_dependence", "no_revision_dependence")
FITTED = ("joint", "pooled", *ABLATIONS)
PUBLIC = ("joint", *COMPARATORS, *ABLATIONS)
MARGINALS = tuple(tuple(tuple(i for i, cell in enumerate(CELLS) if cell[dim] == rank)
                         for rank in range(size)) for dim, size in enumerate(SHAPE))


def project_marginals(weights):
    current = list(weights)
    for _ in range(100):
        prev = current[:]
        for groups in MARGINALS:
            for group in groups:
                factor = 1 / (len(groups) * sum(current[i] for i in group))
                for i in group:
                    current[i] *= factor
        if max(abs(a - b) for a, b in zip(prev, current)) < 1e-12:
            break
    assert all(abs(sum(current[i] for i in group) - 1 / len(groups)) < 1e-9
               for groups in MARGINALS for group in groups)
    return tuple(current)


def train_ranks(probes):
    counts = Counter(mask for _, mask, _ in probes)
    weights = UNIFORM
    for _ in range(100):
        total = [18 / len(CELLS)] * len(CELLS)
        for mask, count in counts.items():
            weight = count / sum(weights[i] for i in mask)
            for i in mask:
                total[i] += weights[i] * weight
        updated = project_marginals(total)
        if max(abs(a - b) for a, b in zip(updated, weights)) < 1e-9:
            return updated
        weights = updated
    return weights


def logloss(weights, mask):
    return -math.log(sum(weights[i] for i in mask))


def choose_ranks(training, validation):
    fitted = train_ranks(training)
    weights = [tuple(w * fit + (1 - w) * base for fit, base in zip(fitted, UNIFORM))
               for w in SHRINKAGE]
    losses = [sum(logloss(candidate, mask) for _, mask, _ in validation) / len(validation)
              for candidate in weights]
    index = min(range(len(losses)), key=losses.__getitem__)
    return weights[index], {"grid": dict(zip(SHRINKAGE, losses)), "weight": SHRINKAGE[index]}


def remove_dependence(weights, dim):
    pooled = Counter()
    for cell, probability in zip(CELLS, weights):
        pooled[cell[:dim] + cell[dim + 1:]] += probability / SHAPE[dim]
    return tuple(pooled[cell[:dim] + cell[dim + 1:]] for cell in CELLS)


def expected(bitmap, weights=UNIFORM):
    return math.fsum(w for bit, w in zip(bitmap, weights) if bit)


@lru_cache(None)
def ambiguity(bitmap):
    if len(set(bitmap)) == 1:
        return bitmap[0], bitmap[0]
    from scipy.optimize import OptimizeWarning, linprog
    lhs = [[int(i in group) for i in range(len(CELLS))] for groups in MARGINALS for group in groups]
    rhs = [1 / len(groups) for groups in MARGINALS for _ in groups]
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Unrecognized options detected.*", category=OptimizeWarning)
        lower = linprog(bitmap, A_eq=lhs, b_eq=rhs, options={"threads": 1})
        upper = linprog([-bit for bit in bitmap], A_eq=lhs, b_eq=rhs, options={"threads": 1})
    assert lower.success and upper.success
    nom = expected(bitmap)
    assert -1e-8 <= lower.fun <= nom + 1e-8 and nom - 1e-8 <= -upper.fun <= 1 + 1e-8
    return max(0, lower.fun), min(1, -upper.fun)


def logistic_features(site, obs, entries, p):
    fall, early, auth, rev = entries
    live = [option for option in auth if option is not None]
    work = obs["work_ticks"]
    average_slack = (sum((min(close, obs["horizon"]) - notice - work) for _, close, notice in live)
                     / len(live) / 10 if live else -1.)
    early_live_version = sum(t is None or t > e + work for t, e in product(rev, early)) / (len(rev) * len(early))
    relative_timing = (obs["fallback_query_tick"] + sum(fall) / 2 - sum(early) / 2) / 10
    surplus = (obs["gross_value"] - obs["exercise_cost"]) / 10
    owner = int(obs["seat"] == "owner")
    offset = math.log(p / (1 - p))
    inputs = (offset / 3, len(live) / len(auth), average_slack, early_live_version,
              relative_timing, int(obs["receiver_has_current_quote"]), surplus, owner)
    return offset, (1, *inputs, site, *(site * x for x in inputs))


def sigmoid(x):
    return 1 / (1 + math.exp(-x)) if x >= 0 else math.exp(x) / (1 + math.exp(x))


def direct_probability(site, obs, entries, p, weights, bounds):
    if p in (0., 1.):
        return p
    offset, features = logistic_features(site, obs, entries, p)
    lower, upper = bounds
    return min(upper, max(lower, sigmoid(offset + sum(w * x for w, x in zip(weights, features)))))


def fit_direct(training, validation):
    def regressors(probes):
        points = []
        for scenario, _, rescue in probes:
            p = expected(scenario.bitmap)
            if p not in (0., 1.):
                offset, features = logistic_features(scenario.site, scenario.observation, scenario.entries, p)
                points.append((offset, features, rescue, ambiguity(scenario.bitmap)))
        return points

    train, valid = regressors(training), regressors(validation)
    fits, losses = [], []
    for ridge in RIDGE:
        weights = [0.] * len(train[0][1])
        for _ in range(240):
            score = [0.] * len(weights)
            for offset, features, rescue, _ in train:
                error = sigmoid(offset + sum(w * x for w, x in zip(weights, features))) - rescue
                for i, feature in enumerate(features):
                    score[i] += error * feature
            weights = [weight - .35 * (gradient / len(train) + ridge * weight)
                       for weight, gradient in zip(weights, score)]
        losses.append(sum((min(upper, max(lower, sigmoid(offset + sum(w * x for w, x in zip(weights, features))))) - rescue) ** 2
                          for offset, features, rescue, (lower, upper) in valid) / len(valid))
        fits.append(weights)
    best = min(range(len(losses)), key=losses.__getitem__)
    return fits[best], {"grid": dict(zip(RIDGE, losses)), "ridge": RIDGE[best]}


def fit_hazard(validation):
    groups = Counter()
    for scenario, _, rescue in validation:
        obs = scenario.observation
        nominal = expected(scenario.bitmap)
        for factor in THRESHOLDS:
            bounds = tuple(sorted(difference(p, obs) for p in ambiguity(scenario.bitmap)))
            key = f"{scenario.site}-{obs['seat']}", factor
            groups[key] += difference(rescue, obs) if hazard_pick(nominal, obs, factor, bounds) else 0
    selection = {}
    for name, _ in groups:
        selection[name] = max(THRESHOLDS, key=lambda factor: (groups[name, factor], -abs(1 - factor), -factor))
    return selection


def hazard_pick(nominal, obs, factor, bounds):
    if bounds[1] <= 1e-12:
        return False
    if bounds[0] > 1e-12:
        return True
    transfer = -difference(0, obs)
    return difference(nominal, obs) + transfer > factor * transfer + 1e-12


def predict(model, site, obs, entries, bitmap, point):
    nominal = expected(bitmap)
    distribution = model["joint"][site]
    b = ambiguity(bitmap)
    bounds = tuple(sorted(difference(p, obs) for p in b))
    weights = {"joint": distribution, "pooled": model["pooled"], "independent": UNIFORM,
               "no_auth_dependence": remove_dependence(distribution, 2),
               "no_revision_dependence": remove_dependence(distribution, 3)}
    probability = {key: expected(bitmap, masses) for key, masses in weights.items()}
    probability["direct"] = direct_probability(site, obs, entries, nominal, model["direct"], b)
    hazard_factor = model["hazard"][f"{site}-{obs['seat']}"]
    picks = {key: difference(p, obs) > 1e-12 for key, p in probability.items()}
    picks.update(wait=False, early=True, point=difference(point, obs) > 1e-12,
                 hazard=hazard_pick(nominal, obs, hazard_factor, bounds),
                 minimax=max(0, -bounds[0]) + 1e-12 < max(0, bounds[1]))
    return picks, probability, weights, bounds


def fit(training, validation):
    rank, rank_info = {}, {}
    for site in (0, 1):
        rank[site], rank_info[site] = choose_ranks(
            [entry for entry in training if entry[0].site == site],
            [entry for entry in validation if entry[0].site == site],
        )
    pooled, pooled_info = choose_ranks(training, validation)
    direct, direct_info = fit_direct(training, validation)
    model = {"joint": rank, "pooled": pooled, "direct": direct, "hazard": fit_hazard(validation)}
    utility = Counter()
    for scenario, _, rescue in validation:
        obs = scenario.observation
        picks, _, _, _ = predict(model, scenario.site, obs, scenario.entries, scenario.bitmap, scenario.point)
        for key, value in picks.items():
            utility[key] += difference(rescue, obs) if value else 0
    mean_utility = {key: utility[key] / len(validation) for key in PUBLIC}
    best = max(COMPARATORS, key=mean_utility.__getitem__)
    return model, {"site_shrinkage": rank_info, "pooled_shrinkage": pooled_info, "direct": direct_info,
                   "mean_gain_vs_wait": mean_utility, "best_comparator": best}
