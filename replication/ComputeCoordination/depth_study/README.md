# Expanded compute-coordination study

The expanded study tests three boundaries of an early quote: whether forecast dependence can improve decisions, whether an early message can change execution on a real process timeline, and whether any gain survives communication costs. It keeps simulated contracts, measured Windows process runs, and a counterfactual replay on a historical workload trace separate. The four-page local report and its reproduction command are the earlier study.

## Offline reproduction

Use Python 3.11 from the project root. Install the exact NumPy and SciPy versions used by the linear-programming stages. After installation, the commands run without a network connection, external workload download, credentials, model weights, or new provider calls.

```sh
python -m pip install -r depth_study/requirements.txt
python -B reproduce_depth.py
```

The runner writes `reproduction_depth/verification.json` and one directory per stage. It checks the archived inputs and the regenerated outputs using `expected_sha256.json`. Use `--out PATH` with an empty directory to keep a separate run. The default reruns the original policy test and its independent-seed replication from the bundled frozen fit. `--refit-policy` regenerates the fit and diagnostic probes before both tests.

| Stage | What the offline command computes | Evidence and scope |
| --- | --- | --- |
| `policy` | Replays the matched-marginal counterexample, 80 held-out seed clusters across four worlds, paired utility contrasts, calibration, and post hoc expected-payoff and probe-cost calculations | Synthetic forecast association and shift. A fitted probability improvement has a distinct economic test. [Policy](policy/README.md) |
| `policy_replication` | Repeats the frozen rule on 80 new seed clusters with stable and swapped associations | No new fit or comparator selection. [Replication plan](policy/REPLICATION.md) |
| `certificate` | Regenerates bypass choices and utilities on two archived DeepSeek captures using the same-signal support and marginal-coupling bounds | Retrospective call and token bypass estimates. Archived solver timing is hardware-specific. [Certificate](certificate/README.md) |
| `live` | Recomputes workload proofs, authorization and deadline checks, paired intervals and readiness curves from the recorded trials | Recorded localhost pipe traffic and CPU work with controlled timings. Readiness curves rescore actual timestamps. [Native experiment](live/README.md) |
| `economics` | Reprices the original causal event outcomes at joint packet and byte tariffs | Archived synthetic behavior at fixed actions, not a measured production cost. [Repricing](economics/README.md) |
| `model_information` | Replays 224 archived responses, independently checks forecast matching and score arithmetic, and diagnoses orientation sensitivity | Model behavior on 56 deliberately constructed matched-marginal templates. [Model information](model_information/README.md) |
| `cost_transfer` | Replays and independently checks all 72 archived responses at three packet prices | Separate 24-template tariff-crossover panel with calibrated forecasts. [Price transfer](model_information/cost_transfer/README.md) |
| `qwen` | Checks and scores the 296 Qwen3.8-Flash responses on the same two frozen panels | Same prompt messages and outcomes. A provider-specific adapter disables thinking and requests the same JSON form. |
| `trace` | Checks the archived external-workload comparison using aggregate replay evidence | Historical job timings drive a hypothetical quote decision. The source workload stays external. [Trace](trace/README.md) |

## Fresh data and optional reruns

The only primary Python dependencies beyond the standard library are NumPy 1.26.4 and SciPy 1.10.1. The native Windows program executes PBKDF2 on a local CPU and uses spawned processes and pipes. A fresh run records new scheduling times. It is excluded from the offline hash comparison.

```sh
python -B reproduce_depth.py --refit-policy --out fresh-depth-fit
python -B depth_study/live/run.py depth_study/live/manifest.json fresh-live
python -B depth_study/live/verify.py depth_study/live/manifest.json fresh-live
python -B depth_study/trace/study.py --out fresh-trace-results.json
```

The raw trace recipe downloads the cleaned HPC2N Seth SWF via the pinned URLs in `trace/source.json` and checks its SHA-256 before parsing. With a local verified copy, add `--workload PATH`. The Parallel Workloads Archive requests attribution. The source job-level table is absent because the archive page does not provide a clear redistribution license. The study includes experiment code, aggregate statistics, and source provenance. The observed start times do not describe historical quote, authorization, or network events.

Both model studies can collect new responses by opting into billed calls. Set `DEEPSEEK_API_KEY` through the process environment and use separate caches.

```sh
python -B depth_study/model_information/capture.py --cache fresh-joint
python -B depth_study/model_information/score.py --cache fresh-joint --output fresh-joint-results
python -B depth_study/model_information/check.py --results fresh-joint-results
python -B depth_study/model_information/cost_transfer/tariff.py capture --cache fresh-tariff
python -B depth_study/model_information/cost_transfer/tariff.py score --cache fresh-tariff --output fresh-tariff-results
python -B depth_study/model_information/cost_transfer/check.py --results fresh-tariff-results
```

The Qwen capture has a separate credential path and preserves the DeepSeek archives. With `DASHSCOPE_API_KEY` in the process environment, this command sends billed requests to the recorded Alibaba endpoint and archives both raw panels in a new folder. Add `--dry-run` to verify the request mapping without calls.

```sh
python -B depth_study/model_information/qwen/capture.py --study depth_study/model_information --output fresh-qwen/raw --workers 6
python -B depth_study/model_information/qwen/independent_check.py --qwen-raw fresh-qwen/raw --output fresh-qwen-check
```

### Exploratory Qwen thinking-mode pilot

The separate pilot freezes 24 templates, 56 prompts and two calls per prompt. The paired requests use the same temperature 0.6, top-p 0.95, and a total completion cap of 2,048 tokens. Only the thinking flag changes within each pair. A separate capture and request configuration define this pilot, so compare its two modes within its chosen templates.

```sh
python -B depth_study/model_information/qwen/thinking_pilot/pilot.py --verify
python -B depth_study/model_information/qwen/thinking_pilot/pilot.py --self-test
python -B depth_study/model_information/qwen/thinking_pilot/score_independent.py --output fresh-thinking-check
```

The verifier rebuilds the paired request and source hashes. The mock stream test checks valid, truncated and illegal completions. The scorer classifies saved responses before interpreting valid actions. To make new billed requests, run `pilot.py --capture` with `DASHSCOPE_API_KEY` from a separate copy of the pilot and its frozen sources.

The frozen model captures, native trial records, and policy simulation outputs are stored in their corresponding stage directories. Research estimates apply to their respective populations. Provider token counts and latency use provider measurements, simulated protocol messages use model units, and local pipe timings describe only the recorded processes and host.
