# Independent audit of the expanded study

On December 1, 2026 (UTC), the unified offline run verified 939 input hashes and 33 output hashes across nine stages. The test used Python 3.11.4, NumPy 1.26.4, and SciPy 1.10.1 on Windows 10 build 19045. Execution took 53.83 seconds inside the runner. The run used a temporary copy containing only the 939 declared inputs and the expected digest manifest. The original project directories, model weights, the job-level external trace, and reference results other than declared inputs were absent from the copy. The three API-key environment variables and `PYTHONPATH` were empty.

```powershell
$env:PYTHONPATH = ''
$env:DEEPSEEK_API_KEY = ''
$env:OPENAI_API_KEY = ''
$env:DASHSCOPE_API_KEY = ''
python -B reproduce_depth.py --out $fresh_output_directory
```

The [independent run manifest](depth_replay_manifest.json) records the observed artifact digests, stage times and digest of the input manifest. The [reproduction guide](../depth_study/README.md) gives exact optional commands for fresh model capture, native acquisition and complete external-trace reconstruction. The earlier study remains separately reproducible with its standard-library `reproduce.py` entry point and [previous audit](INDEPENDENT_REPLAY.md).

A separate isolated `policy/run.py fit --out <fresh-directory>` run took 29.84 seconds and matched all three frozen fit and probe digests. The default combined run already tested those inputs with the original held-out cases and the independently seeded replication.

The native pre-capture manifest matched its three source hashes. The model panels had exact coverage of all 224 and 72 request hashes respectively, distinct provider response IDs within each panel, and token totals that reconciled to prompt plus completion counts. Raw records were checked locally. The verification output exposes only aggregate counts and digests.

| Stage | Checked artifacts | Verification and main result |
| --- | ---: | --- |
| Policy | 10 | The default copies three frozen fit/probe artifacts and regenerates the witness, held-out decisions, utility, calibration and probe-cost diagnostic. The stable mean utility gain over the validation-selected hazard policy is +0.01382 units per contract [−0.00097, +0.02939]. [Primary analysis](../depth_study/policy/results/summary.json) |
| Policy replication | 2 | The same fit was applied to 80 new seed clusters, 3,840 contracts each in the stable and swapped worlds. The average paired joint log-loss reduction versus the independent forecast was +0.81951 and −0.90143 respectively. Utility was a separate secondary endpoint. [Replication](../depth_study/policy/replication_results/summary.json) |
| Certificate | 2 | Directly replayed both independent archives of the same 144 requests. The support bound resolves 98 cases, the marginal-constrained bound 114. The primary incremental net utility of the latter over the former was +0.00690 [−0.00918, +0.02389]. Avoided calls and tokens are retrospective counterfactual counts. [Replay and status](../depth_study/certificate/README.md) |
| Native process trials | 5 | Rechecked 1,248 trials, 2,816 result frames and 224 workload proofs. The recorded 75 ms window gives 96/96 versus 95/96 without added delay, and 94/96 versus 0/96 with the controlled 40 ms release wait. The checker regenerates estimates and intervals from recorded frames. [Native evidence](../depth_study/live/README.md) |
| Packet and byte tariffs | 4 | Regenerated paired repricing on 6,144 frozen simulation cases. At 0.35 per packet the mean push advantage changes from +0.07998 at zero byte cost to −0.04348 when adding 0.001 per byte. The replay holds the already executed communication and actions fixed. [Repricing](../depth_study/economics/results/summary.json) |
| DeepSeek forecast information | 4 | Reverified 224 exact model request bodies and the matched constraints for 56 templates. The joint table beats the formatting-matched product-table reference by +0.23278, while the joint-minus-swapped diagnostic on action-switching templates is +0.00808 [−0.04978, +0.05916]. [Information panel](../depth_study/model_information/README.md) |
| DeepSeek price transfer | 2 | Replayed and independently checked 72 archived responses on 24 templates under price-only changes. On the 12 templates with optimal-action crossovers, the model's three-price sequence is exact on one. [Price panel](../depth_study/model_information/cost_transfer/README.md) |
| Qwen on both matched panels | 3 | Verified all 296 exact provider envelopes and responses, with 224 on forecast information and 72 on price transfer. Action agreement with DeepSeek was 165/224 and 61/72. The pooled joint-table difference was +0.07141 [0.02032, 0.12312] and the paired tariff-transfer difference was −0.12663 [−0.23674, −0.00467], in both cases Qwen minus DeepSeek. Both models switched correctly on 3/40 information templates. Qwen had zero complete crossover sequences on the 12 tariff templates. [Independent matched rerun](../depth_study/model_information/qwen/independent_results/summary.json) |
| Historical workload | 1 | Independently recomputed point estimates and comparator selection at all tested prices from archived aggregate counts. At cost 0.20 the full-history policy is behind the recent-rate baseline by −0.00284 per decision. The [raw-trace procedure](../depth_study/trace/README.md) rebuilds the paired intervals from the pinned external trace. |

The scheduler, assumed information and costs differ across studies. The synthetic utility results are conditional on the recorded model and simulation settings. Native measurements use a single Windows host and include controlled release timing. The historical trace records jobs and coarse workload, while the quote, its transport and authorization are counterfactual assumptions. The source site requests attribution and publishes no clear redistribution terms for the cleaned job-level file, so the offline command uses archived aggregate counts and leaves full trace reconstruction to the documented download command. Provider usage is reported separately from simulated packet and byte charges and native execution time.
