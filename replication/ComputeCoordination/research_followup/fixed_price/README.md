# Fixed-price paired forecast panel

Eight contracts test decisions when tariffs, both marginal distributions, the largest rescuable cell probability, and the displayed timing states stay fixed. Each contract has two total rescuable probabilities and two layouts of the nonrescuable frequency counts. The panel has four receiver contracts and four quote-owner contracts.

The exact rule uses the sign of rQ−C. The smallest absolute margin is 0.2201363636 utility units. Any deterministic policy given only the fixed prices, the two marginals, the largest rescued cell, or any combination of those inputs gets at most 16 of 32 actions and cannot get all four actions correct for any contract. The explicitly computed marginal-product and maximum-cell rules each get 16 of 32. [PROTOCOL.md](PROTOCOL.md) specifies the design, collection, stopping and scoring rules.

## Results

| Model | Assigned / attempted / received / scorable conditions | Correct actions | All four correct / assigned templates | Incomplete templates | Both reversal endpoints correct | Choices retained under nonrescue relocation | Reverse flips | Mean utility loss |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| DeepSeek Flash-1017, both sessions | 32 / 32 / 32 / 32 | 15/32 | 0/8 | 0 | 1/16 | 13/16 | 2/16 | 0.1906 |
| Qwen3.8-Flash, hosted | 32 / 1 / 0 / 0 | — | 0/8 | 8 | — | — | — | — |
| Qwen2.5-1.5B-Instruct, Q4_K_M, local | 32 / 32 / 32 / 32 | 17/32 | 0/8 | 0 | 1/16 | 13/16 | 0/16 | 0.1670 |

Both models with scorable answers had eight complete templates and a complete-template accuracy of 0/8. The hosted Qwen condition was attempted twice and both network calls timed out before any HTTP status arrived. All 16 reversal pairs and 16 stability pairs lack scorable endpoints for that model.

DeepSeek answered 19 conditions in the original session at 13:29:14–13:30:56 UTC on 1 December 2026. A Windows metadata rename failed after the nineteenth reply was archived. The original 19 replies included 8 correct actions and a mean utility loss of 0.1904536. Only one template was complete and it was incorrect. The authorized administrative continuation ran only the 13 conditions previously undispatched and used the original bodies and order. It returned 13 scorable actions, 7 correct, and a mean loss of 0.1908469 at 13:35:11–13:35:29 UTC. All 32 replies returned the deepseek-flash alias and the same opaque system_fingerprint value. The archived responses expose no independent model-version field. [Continuation protocol](DEEPSEEK_CONTINUATION.md)

## Offline reproduction

From the root of the ComputeCoordination repository, run the following with Python 3:

~~~text
python research_followup/fixed_price/design.py
python research_followup/fixed_price/report.py --local research_followup/fixed_price_local/raw_responses.jsonl --out fixed_price_replay
~~~

The first command checks the lock, regenerates the expected panel in memory, and verifies the analytical oracle against the existing event scheduler. The second command checks the administrative continuation, then writes results.json, conditions.csv, and pairs.csv using only the archived responses. It reports the scorable and assigned denominators independently. Compare the generated files with the corresponding files in results/. The independent integer-tick replay is documented in the sibling fixed_price_audit directory. The local capture manifest and its decoding configuration are in the sibling fixed_price_local directory.

| Archive | Contents |
| --- | --- |
| lock.json | Freeze time, design seed, and SHA-256 hashes |
| cases.jsonl | Eight template records with timing, counts and expected actions for four conditions each |
| requests.jsonl | The 32 exact model message pairs in send order, shared across runtimes |
| hosted_requests.jsonl | The 64 exact first-party request bodies, including model identifiers and decoding settings |
| hosted_attempts.jsonl | UTC claims recorded before dispatch, including the model and attempt number |
| hosted_records.jsonl | UTC start and finish times, endpoint, HTTP status, full successful provider bodies and categorized transport failures |
| hosted_session.json | Provider stop reasons, counts and collection times |
| hosted_failure.json | Windows rename failure and the pre-failure and staged session metadata |
| deepseek_continuation_lock.json and deepseek_continuation_requests.jsonl | Independent lock and original ordered suffix selected from undispatched coordinates |
| deepseek_continuation_attempts.jsonl, deepseek_continuation_records.jsonl, and deepseek_continuation_session.json | Continuation claims, raw replies and times |
| results/ | Offline model summaries and per-condition and paired response tables |

## Provider provenance

| Role in experiment | Requested API ID | Official model documentation |
| --- | --- | --- |
| DeepSeek hosted | deepseek-flash | DeepSeek identifies the alias as DeepSeek-V4.1-Flash-1017. [Alias mapping](https://api-docs.deepseek.com/quick_start/pricing/) · [Version announcement](https://api-docs.deepseek.com/news/news261017/) |
| Qwen hosted | qwen3.8-flash | Qwen documents Qwen3.8-Flash and its Beijing endpoint. [API reference](https://www.qianwenai.com/models/qwen3.8-flash#api-reference) |
| Qwen local | Archived GGUF | The local manifest records the llama.cpp build, quantized weight digest and decoding settings. [Weight revision](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9) |

These deliberately constructed contracts support a behavioral comparison with the held-feature baselines. Inferring how a model computed each answer would require further evidence. Other rules using additional information can approximate the oracle on this small panel. In particular, utility prices give a contract-specific threshold, and a threshold using rescuable probability alone can fit a substantial subset. The independent replay reports these diagnostic shortcut checks.
