# MAMUBench token-budget supplement

The scripted benchmark uses seven token-budget scenarios from the MAMUBench API-key environment, five seeded epochs per scenario and five scripted allocation conditions. The fixed and selective messaging conditions match in all 35 pairs on official welfare, completed jobs and spent and wasted tokens. The selective condition sends 180 direct messages versus 640 for fixed messaging, a 71.875% reduction. The allocator, scenario mix and scripted message policy bound this result.

## Recalculate the comparison

From the repository root, use Python 3.11 or later. The command checks the archived episode blocks and cell means, then prints the paired comparison as JSON.

```sh
python -B supplements/mamubench/summarize.py
```

`recorded/rule/` contains the 175 episode readouts and their scenario/condition means. `recorded/qwen/` and `recorded/sol/` preserve two smaller exploratory decision probes and their readouts. The Qwen probe changes the priority-classification prompt in two scenarios. The Sol probe supplies independent labels for the coordinator's direct prompt in the same scenarios. The probes have different coverage from the scripted comparison.

## Rerun against the pinned upstream environment

Use a clean checkout of MAMUBench at `b6c2f757133303d890a4b1fee508b3437cfb3617` and Python 3.12 in a separate environment. With that interpreter active, run the following commands from the repository root. Replace `PATH_TO_MAMUBENCH` with the checkout location. The adapter checks the required upstream files against its bundled SHA-256 manifest before loading the environment. The installed dependencies and checkout are sufficient for local scripted replay.

```sh
python -m pip install -r supplements/mamubench/requirements.txt
python -B -X utf8 supplements/mamubench/replay.py --upstream PATH_TO_MAMUBENCH --output supplements/mamubench/results/rule
python -B supplements/mamubench/summarize.py --readouts supplements/mamubench/results/rule
```

To add the two archived decision replays, use the same pinned checkout and interpreter.

```sh
python -B -X utf8 supplements/mamubench/replay.py --upstream PATH_TO_MAMUBENCH --scenarios stakes_100 peq_brb_n4_69 --epochs 3 --llm-recorded supplements/mamubench/recorded/qwen/model_decisions.json --output supplements/mamubench/results/qwen
python -B -X utf8 supplements/mamubench/replay.py --upstream PATH_TO_MAMUBENCH --scenarios stakes_100 peq_brb_n4_69 --epochs 3 --arms coordinator --model-prompts direct --llm-recorded supplements/mamubench/recorded/sol/model_decisions.json --output supplements/mamubench/results/sol
```

The adapter builds official cells and uses the official tool router, simulated time and outcome scorer to run a scripted allocator. The provider-driven episodes in the original MAMUBench paper use a separate launcher.

For this release, the offline comparison was checked against all 175 archived readouts, and the optional replay adapter verified all 96 pinned runtime files. The installed embedded Windows Python 3.12 interpreter stopped at its `_ssl` DLL during the optional engine smoke test, before the first episode. The archived comparison runs with the Python standard library on its own.

Upstream sources and attribution are available in the [pinned MAMUBench repository](https://github.com/safety-research/MAMUBench/tree/b6c2f757133303d890a4b1fee508b3437cfb3617). See the [upstream MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md) for terms and attribution on the upstream benchmark components.
