"""Exploratory paired repricing of the archived asynchronous simulator trials."""

import argparse
import csv
import gzip
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path


PACKET = (0, .05, .10, .15, .20, .25, .30, .35, .40, .45, .50, .75, 1, 2, 10)
BYTE = (0, .00025, .0005, .000648, .00075, .001, .0015, .002, .004, .008, .01)
POLICIES = ('skip', 'ask', 'push')
COMPONENTS = ('gain', 'total_packets', 'bytes')
CONTRASTS = (('ask', 'skip'), ('push', 'skip'), ('push', 'ask'))
BOOTSTRAP_SEED = 528103
BOOTSTRAP_DRAWS = 4_000
BASE = Path(__file__).resolve().parent


def read(path):
    clusters = defaultdict(list)
    with gzip.open(path, 'rt', encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['design'] == 'asynchronous':
                clusters[int(row['cluster'])].append(row)
    assert sorted(clusters) == list(range(75062001, 75062097))
    assert {len(group) for group in clusters.values()} == {64}
    assert len({row['case'] for group in clusters.values() for row in group}) == 6_144
    def counts(group, policy):
        # The archived push_gain field is the paired incremental gain, unlike skip_gain and ask_gain.
        # Value minus exercise reconstructs comparable absolute gross gains for all three arms.
        gross = sum(int(row[f'{policy}_value']) - int(row[f'{policy}_exercise']) for row in group)
        if policy == 'push':
            skip_gross = sum(int(row['skip_value']) - int(row['skip_exercise']) for row in group)
            assert gross - skip_gross == sum(int(row['push_gain']) for row in group)
        return (gross, *(sum(int(row[f'{policy}_{component}']) for row in group) for component in COMPONENTS[1:]))

    return [{policy: counts(group, policy) for policy in POLICIES}
            for _, group in sorted(clusters.items())]


def difference(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def average(vectors, n):
    return tuple(sum(items) / n for items in zip(*vectors, strict=True))


def value(vector, packet, byte):
    gross, packets, bytes_ = vector
    return gross - packet * packets - byte * bytes_


def export(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def calculate(clusters):
    case_count = len(clusters) * 64
    whole = {p: average([row[p] for row in clusters], case_count) for p in POLICIES}
    contrasts = {f'{a}_minus_{b}': difference(whole[a], whole[b]) for a, b in CONTRASTS}
    resamples = {key: [] for key in contrasts}
    paired = [{f'{a}_minus_{b}': difference(row[a], row[b]) for a, b in CONTRASTS} for row in clusters]
    randomizer = random.Random(BOOTSTRAP_SEED)
    for _ in range(BOOTSTRAP_DRAWS):
        sampled = randomizer.choices(paired, k=len(clusters))
        for key in contrasts:
            resamples[key].append(average([row[key] for row in sampled], case_count))
    grid = []
    for p in PACKET:
        for b in BYTE:
            nets = {key: value(vector, p, b) for key, vector in whole.items()}
            point = {'packet_price': p, 'byte_price': b,
                     **{f'{key}_net': result for key, result in nets.items()},
                     'best_fixed': max(nets, key=nets.__getitem__)}
            for key, vector in contrasts.items():
                samples = sorted(value(bootstrap, p, b) for bootstrap in resamples[key])
                point.update({key: value(vector, p, b), key + '_lo95': samples[100],
                              key + '_hi95': samples[3899]})
            grid.append(point)
    frontier = []
    for key, (gross, packets, bytes_) in contrasts.items():
        for other in PACKET:
            frontier.append({'contrast': key, 'fixed_price_dimension': 'packet', 'fixed_price': other,
                             'varying_price_dimension': 'byte', 'zero_price': (gross - other * packets) / bytes_,
                             'slope_in_varying_price': -bytes_})
        for other in BYTE:
            frontier.append({'contrast': key, 'fixed_price_dimension': 'byte', 'fixed_price': other,
                             'varying_price_dimension': 'packet', 'zero_price': (gross - other * bytes_) / packets,
                             'slope_in_varying_price': -packets})
    return whole, contrasts, grid, frontier


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=BASE.parents[1] / 'core/causal/results/pairs.csv.gz')
    parser.add_argument('--out', type=Path, default=BASE / 'results')
    args = parser.parse_args()
    clusters = read(args.input)
    means, contrasts, grid, frontier = calculate(clusters)
    args.out.mkdir(parents=True, exist_ok=True)
    export(args.out / 'tariff_grid.csv', grid)
    export(args.out / 'break_even.csv', frontier)
    export(args.out / 'components.csv', [
        {'estimate': name, **dict(zip(COMPONENTS, vector, strict=True))}
        for name, vector in {**means, **contrasts}.items()])
    landmarks = [row for row in grid if row['packet_price'] in (.05, .35) and row['byte_price'] in (0, .001)]
    assert len(landmarks) == 4
    legacy_point = next(row for row in landmarks if row['packet_price'] == .35 and row['byte_price'] == 0)
    matched_point = next(row for row in landmarks if row['packet_price'] == .35 and row['byte_price'] == .001)
    assert round(legacy_point['push_minus_skip'], 3) == .080
    assert round(matched_point['push_minus_skip'], 5) == -.04348
    summary = {'exploratory': True, 'cases': len(clusters) * 64, 'clusters': len(clusters),
               'bootstrap_draws': BOOTSTRAP_DRAWS, 'bootstrap_seed': BOOTSTRAP_SEED,
               'input_compressed_sha256': hashlib.sha256(args.input.read_bytes()).hexdigest(),
               'input_plain_sha256': hashlib.sha256(gzip.decompress(args.input.read_bytes())).hexdigest(),
               'landmarks': landmarks}
    (args.out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
