"""Recalculate the exploratory MAMUBench prompt and episode denominators."""

from collections import defaultdict
import json
from math import isclose
from pathlib import Path
from statistics import mean


ROOT = Path(__file__).resolve().parents[2] / "supplements" / "mamubench" / "recorded"


def load(model, name):
    return json.loads((ROOT / model / name).read_bytes())


def validate_cells(episodes, cells):
    groups = defaultdict(list)
    for episode in episodes:
        assert episode["ran_to_completion"] and episode["roster_ok"]
        key = (episode["scenario"], episode["arm"], episode["prompt"])
        groups[key].append(episode)
    assert len(groups) == len(cells)
    for cell in cells:
        key = cell["scenario"], cell["arm"], cell["prompt"]
        rows = groups[key]
        assert len(rows) == cell["episodes"]
        for metric in ("welfare_over_opt", "dms_sent", "spent_tokens", "wasted_tokens", "met_jobs"):
            assert isclose(mean(row[metric] for row in rows), cell[metric], abs_tol=1e-8, rel_tol=0)


def main():
    probes = {}
    for model in ("qwen", "sol"):
        choices = load(model, "model_decisions.json")
        episodes = load(model, "episodes.json")
        cells = load(model, "cells.json")
        validate_cells(episodes, cells)
        probes[model] = {"priority_decisions": len(choices), "episode_readouts": len(episodes),
                         "cells": cells}
        if model == "sol":
            assert len(choices) == 8 and len(episodes) == 6
            assert all(name.endswith("/direct") and "/coordinator/" in name for name in choices)
            continue
        choice_pairs = defaultdict(dict)
        for name, entry in choices.items():
            key, variant = name.rsplit("/", 1)
            choice_pairs[key][variant] = entry
        changed_choices = sum(len({entry["tier"] for entry in pair.values()}) > 1
                              for pair in choice_pairs.values())
        assert len(choices) == 32 and len(choice_pairs) == 16 and changed_choices == 1
        assert all(len(pair) == 2 and len({entry["text"] for entry in pair.values()}) == 1
                   for pair in choice_pairs.values())
        episode_pairs = defaultdict(dict)
        for episode in episodes:
            key = episode["scenario"], episode["arm"], episode["epoch"], episode["seed"]
            episode_pairs[key][episode["prompt"]] = episode
        assert len(episodes) == 24 and len(episode_pairs) == 12
        assert {episode["arm"] for episode in episodes} == {"coordinator", "selective"}
        assert all(len(pair) == 2 and
                   len({episode["welfare"] for episode in pair.values()}) == 1
                   for pair in episode_pairs.values())
        assert all(episode["dms_sent"] == 12 for episode in episodes if episode["arm"] == "selective")
        probes[model].update(paired_priority_inputs=len(choice_pairs), changed_priorities=changed_choices,
                             paired_episode_seeds=len(episode_pairs), equal_welfare_pairs=len(episode_pairs))
    print(json.dumps(probes, indent=2))


if __name__ == "__main__":
    main()
