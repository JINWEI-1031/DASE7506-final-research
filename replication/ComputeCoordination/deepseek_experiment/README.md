# DeepSeek communication decisions

This experiment captures one DeepSeek decision per frozen time-zero snapshot and replays both legal actions through the same reservation protocol. The receiver can ask or wait. The owner can push or wait. The set of 144 independently seeded contracts balances seat, transport regime, and contract profile across 24 strata.

## Offline reproduction

Python 3.11 or later. All scripts use the standard library. From the repository root run:

```text
python deepseek_experiment/study.py
python deepseek_experiment/evaluate.py
python deepseek_experiment/repeat_audit.py
```

The first command checks SHA-256 hashes and reconstructs the frozen cases and requests. The second verifies the complete local capture and re-creates these files in `deepseek_experiment/results/`:

| File | Contents |
| --- | --- |
| `summary.json` | Pooled and seat-specific policy means, paired 95% intervals at the primary price, price sensitivity, and provider token totals |
| `contracts.jsonl` | Every realized contract, the alternative legal arms, policy choices, and scores |
| `examples.jsonl` | Event traces for pre-specified extreme gain, loss and hindsight-regret cases |
| `repeat_summary.json` | Agreement and transitions between the primary and supplementary captures, paired differences and usage |
| `repeat_contracts.jsonl` | The primary and repeat decisions and utility change for each matched contract |

Use `--output <folder>` to replay into a separate result directory. The archived provider records in `raw/` and `repeat_raw/` include the action content, response identity, timestamp, elapsed time, usage metadata and request hash. `requests.jsonl` contains the exact API bodies. `cases.jsonl` contains the exogenous realizations used in simulation. The study protocol documents the pre-fixed metrics, bootstrap, price and exemplars. The supplementary protocol documents the repeatability audit. The scheduler in `simulator.py` duplicates the project's core causal scheduler, originally at `round3/causal/model.py`.

The primary price is 0.35 simulator units per packet plus 0.001 units per byte. A successful reservation also incurs exercise cost. Model tokens and wall-clock latency are provider measurements and are reported separately from simulated communication and timing.

Compare policies within seats or over the specified equal seat mixture. The two seats have different legal actions and seat-specific immediate latency forecasts, so the between-seat means reflect both. The forecast is known by construction and the exact policy can enumerate it. Its expected-utility comparison averages over all forecast possibilities. The primary realized comparison uses one sampled future per contract.

## Optional fresh provider capture

Set `DEEPSEEK_API_KEY` in the shell environment. Fresh capture issues billed requests to the DeepSeek API. Use a separate folder to preserve the archived response sample.

```text
python deepseek_experiment/collect.py --cache fresh-deepseek
python deepseek_experiment/evaluate.py --cache fresh-deepseek --output fresh-deepseek-results
```

The collector validates and reuses present response records. It uses up to six workers and attempts a missing request up to three times for transient transport, transient HTTP, or invalid response errors. The first uncached call serves as an API validation check. A later run can resume remaining requests. Live results can vary across provider calls and versions even at temperature zero. The saved benchmark uses `deepseek-flash`, disabled thinking, temperature zero, a 96-token maximum and a JSON action object. [DeepSeek API reference](https://api-docs.deepseek.com/api/create-chat-completion/)
