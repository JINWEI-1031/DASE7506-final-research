# ComputeCoordination

This project studies when an early message is worth sending to coordinate scarce compute. The [expanded study](depth_study/README.md) adds a prospective forecast-policy replication, a native Windows process experiment, an external historical workload evaluation and two controlled panels with DeepSeek and Qwen. The earlier study covers the initial causal timing simulator, selective-inquiry policy and archived model decisions.

The [follow-up study](research_followup/README_CN.md) includes a new blinded test with 48 scorable API responses from each model. Neither model chose all four optimal actions on any of the eight notice-by-forecast contracts. The [blinded study](research_followup/blinded_models/README.md) reports the tariff results and links to the response ledger. The [paper framework](paper/PAPER_FRAMEWORK_CN.md) sets out how these results and the earlier evidence fit into the course paper.

## Reproduce the expanded study

```sh
python -m pip install -r depth_study/requirements.txt
python -B reproduce_depth.py
```

The offline command rebuilds summaries from the frozen policy, archived model decisions and recorded native trials. It also verifies the workload comparison's archived aggregate arithmetic. See the [expanded reproduction guide](depth_study/README.md) and [independent audit](verification/DEPTH_AUDIT.md) for the separate native experiment, provider collection and raw workload instructions.

## Reproduce the earlier study

Run this command from the repository root with Python 3.11 on Windows or Linux. The reproduction uses the Python standard library and the included frozen inputs and model responses. It runs offline without model weights or an API key.

```sh
python -B reproduce.py
```

The command writes to `reproduction/` and verifies 20 SHA-256 digests against the reference outputs. It hashes the uncompressed contents of gzip files and normalizes line endings. The core stages took about two minutes in a clean Windows copy with Python 3.11.4. The two selective-inquiry simulations each bind to one available logical CPU. Runtime depends on hardware.

Use `--out PATH` to write elsewhere or `--core-only` to run just the three deterministic simulation stages. The hash report is `verification.json` in the chosen output directory.

| Output under `reproduction/` | Evidence |
| --- | --- |
| `causal/summary.json`, `causal/witnesses.json` | Omission changes 314 of 6,144 asynchronous case outcomes. An early push fully recovers 295 of those 314 losses. |
| `selective/paired_intervals.csv` | In the original held-out study of 1,536 contracts, the selected policy's 95% intervals for priced value include zero against the development-selected fixed comparator at both tariffs. |
| `selective_prospective/prospective_intervals.csv` | The prospective heuristic gains priced value in the shifted mixture at both tariffs. Its intervals include zero in the matched-prefix population with independently drawn hidden futures. |
| `deepseek/summary.json`, `deepseek/contracts.jsonl` | 144 archived DeepSeek responses. The replay compares those actions with fixed and forecast-based policies on identical simulated contracts. |

The simulator computes value from a successfully exercised reservation, less execution and communication costs. Simulated ticks, packets and bytes are distinct from provider latency and token usage. The experiments use synthetic contracts.

## Model capture and supplementary checks

The [DeepSeek experiment](deepseek_experiment/README.md) documents the prompts, cases, recorded-response replay, and optional fresh capture. To capture a new sample, set `DEEPSEEK_API_KEY` in the shell environment and use a separate cache. The first command makes billed requests. The second replays the resulting sample locally. Fresh captures can differ from the archived sample.

```sh
python -B deepseek_experiment/collect.py --cache fresh-deepseek
python -B deepseek_experiment/evaluate.py --cache fresh-deepseek --output fresh-deepseek-results
```

The optional repeat audit compares two archived DeepSeek responses to each of the 144 identical requests. It runs offline and reports 121 of 144 exact action agreements.

```sh
python -B deepseek_experiment/repeat_audit.py
```

The [Qwen witness](qwen_witness/README.md) replays one previously recorded Qwen2.5-1.5B-Instruct trace. Delaying the binding transfer order to tick 13 loses the reservation in this example. Delaying the direct reply by three ticks preserves it.

```sh
python -B qwen_witness/replay.py --out qwen_witness_replay.json
```

The [MAMUBench supplement](supplements/mamubench/README.md) recalculates an external scripted comparison from the archived episode readouts. A separate workflow can rerun those episodes using a pinned upstream checkout.

```sh
python -B supplements/mamubench/summarize.py
```

## Repository map

| Path | Contents |
| --- | --- |
| [core/causal](core/causal) | Event simulator, independent timing oracle, preregistered design and outputs |
| [core/round3/selective](core/round3/selective) | Policy fit, held-out and prospective input freezes, paired results and plot |
| [core/resource](core/resource) and [core/resource_robustness](core/resource_robustness) | Shared protocol simulator, parser, scorer and CPU-affinity implementation |
| [deepseek_experiment](deepseek_experiment) | Study design, fixed inputs, archived responses and replay |
| [qwen_witness](qwen_witness) | Archived decision and transfer-timing witness |
| [supplements/mamubench](supplements/mamubench) | External replay adapter, recorded readouts and upstream notices |
| [depth_study](depth_study/README.md) | Expanded experiments, raw and derived evidence, and exact dependency pins |
| [research_followup](research_followup/README_CN.md) | Follow-up experiments, fresh blinded model responses and offline verification |
| `paper/` | Course PDF and editable document source |
| `paper/preliminary/` | Earlier four-page draft |
