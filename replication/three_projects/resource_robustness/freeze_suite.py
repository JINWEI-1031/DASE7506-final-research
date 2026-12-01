"""Freeze fresh contracts before evaluating either protocol (Python 3.11+)."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import sys
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESOURCE = HERE.parent / "resource"
sys.path.insert(0, str(RESOURCE))
from language import Quote
from run import REGIMES
from scenarios import render
from simulation import Case, Notice

SEEDS = tuple(range(9063101, 9063113))
FAMILIES = ("sparse_random", "dense_random", "reversals", "no_margin", "active_quotes", "cache_deadline")
N = 48
LABELS = ("low", "high_revision_metered")
DATA = HERE / "data"
SOURCE_FILES = [HERE / "PLAN.md", Path(__file__), *[RESOURCE / name for name in
                ("cache_audit.py", "simulation.py", "scoring.py", "run.py", "scenarios.py", "language.py")]]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_hashes():
    return {path.relative_to(HERE.parent).as_posix(): sha(path.read_bytes().replace(b"\r\n", b"\n"))
            for path in SOURCE_FILES}


def paired_contract(seed, family, index):
    # Independent deterministic stream for every contract; adding a family cannot shift prior streams.
    rng = random.Random(f"{seed}/{family}/{index}")
    starts = tuple(t + rng.randrange(2) for t in (6, 13, 20, 27))
    cost = tuple(rng.randrange(7) for _ in starts)
    owners = tuple(rng.choice("AB") for _ in starts)
    side = rng.choice("AB")
    peer = "B" if side == "A" else "A"
    latency = rng.choice((1, 2, 3))
    last = {}
    notices = []

    def add(tick, author, quote=None):
        previous = last.get(author)
        if quote is None:
            rev, quote = previous
        else:
            rev = 0 if previous is None else previous[0] + 1
        last[author] = rev, quote
        wording = render(quote, author, rng.choice((1, 2)))
        notices.append(Notice(tick, author, rev, wording, quote))

    def unconstrained(tick):
        values = tuple(rng.choice((-1, 0, 0, 2, 6, 12, 18, 20)) for _ in starts)
        return Quote(values, rng.randrange(5), rng.randrange(4), rng.choice((tick+2, tick+6, 30)))

    def polarized(high):
        band = (13, 15, 17, 18, 20) if high else (0, 0, 1, 2)
        return tuple(rng.choice(band) for _ in starts)

    if family in ("sparse_random", "dense_random"):
        if rng.randrange(4) == 0:
            owners = (side,) * 4
        number = rng.randint(1, 4) if family == "sparse_random" else rng.randint(8, 14)
        add(0, "A", unconstrained(0))
        add(0, "B", unconstrained(0))
        for tick in sorted(rng.sample(range(1, 26), number)):
            add(tick, rng.choice("AB"), None if rng.random() < 0.18 else unconstrained(tick))
    elif family in ("reversals", "active_quotes"):
        add(0, side, Quote(polarized(True), 4, 0, 30))
        add(0, peer, Quote(polarized(False), 4, 0, 30))
        if family == "reversals":
            for i, tick in enumerate(sorted(rng.sample(range(1, 25), rng.randint(4, 9)))):
                for author, high in ((side, bool(i % 2)), (peer, not bool(i % 2))):
                    add(tick, author, Quote(polarized(high), 4, 0, 30))
        else:
            for tick in sorted(rng.sample(range(1, 26), rng.randint(4, 9))):
                vals = tuple(rng.choice((0, 1, 16, 20)) for _ in starts)
                add(tick, rng.choice("AB"), Quote(vals, 4, 0, 30))
    elif family == "no_margin":
        owners = (side,) * 4
        add(0, side, Quote(polarized(True), 0, 4, 30))
        add(0, peer, Quote((0,)*4, 0, 0, 30))
        for tick in sorted(rng.sample(range(1, 26), rng.randint(2, 8))):
            author = rng.choice("AB")
            add(tick, author, None if rng.random() < 0.65 else last[author][1])
    elif family == "cache_deadline":
        owners = (side,) * 4
        latency = rng.choice((1, 2))
        add(0, side, Quote(polarized(True), 0, 4, 30))
        add(0, peer, Quote(polarized(True), 0, 0, 30))
        warm = rng.choice((1, 2))
        release = warm + 2 * latency + rng.randint(1, 3)
        add(warm, side)
        add(release, side, Quote(polarized(False), rng.randint(1, 4), 0, release + latency))
    else:
        raise ValueError(family)
    return Case(f"{seed}/{family}/{index:02d}", family, "robustness", starts, owners,
                cost, latency, 20, tuple(notices))


def freeze(folder):
    folder.mkdir(parents=True, exist_ok=True)
    data = folder / "contracts.jsonl.gz"
    manifest = folder / "freeze.json"
    if data.exists() or manifest.exists():
        raise FileExistsError("Choose a new output folder for regeneration")
    digest = hashlib.sha256()
    with data.open("xb") as dest, gzip.GzipFile(filename="", fileobj=dest, mode="wb", mtime=0) as stream:
        for seed in SEEDS:
            for family in FAMILIES:
                for index in range(N):
                    case = paired_contract(seed, family, index)
                    line = (json.dumps(asdict(case), separators=(",", ":")) + "\n").encode()
                    digest.update(line)
                    stream.write(line)
    record = dict(seeds=SEEDS, families=FAMILIES, per_cell=N, contracts=N*len(SEEDS)*len(FAMILIES),
                  uncompressed_sha256=digest.hexdigest(), sources=source_hashes(),
                  budgets={label: asdict(REGIMES[label]) for label in LABELS})
    manifest.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(record["contracts"], record["uncompressed_sha256"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=DATA)
    freeze(cli.parse_args().out)
