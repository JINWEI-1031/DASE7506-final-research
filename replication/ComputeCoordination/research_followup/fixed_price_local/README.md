# Local Qwen on the fixed-price coordination panel

Qwen2.5-1.5B-Instruct Q4_K_M uses the same 32 frozen system/user message pairs and presentation order as the hosted models. The system message uses the explicit single-field `action` instruction from the [prompt clarity experiment](../prompt_clarity/README.md). The local request body includes the messages and inference settings. The shared scorer reads the oracle and scores only the captured responses.

The local configuration preserves the earlier experiment's generic JSON-object output mode, temperature zero, seed 7506 and 96 generated tokens. llama.cpp b12864 (commit `2924a0e26`) runs on CPU with four generation and batch threads, one slot, a 2,048-token context, context shifting disabled and no warmup. Model weights use GGUF revision `91cad51170dc346986eccefdc2dd33a9da36ead9`. The [request manifest](request_manifest.json) records both binary checksums. Capture checks the checkpoint and executable against those digests and compares the server build, chat template and generation settings against the prior run.

## Results

The December 1, 2026 capture completed all 32 requests in one session. Every response returned HTTP 200 and passed the strict parser. The model chose the optimal action in 17/32 conditions, with 0/8 templates fully correct and all eight templates complete. Both decisions were correct in 1/16 action-reversal pairs. The other pairs retained early communication 14 times and waiting once. The model retained its action in 13/16 pairs that moved unrelated frequency counts. Mean utility loss was 0.166989 over all 32 assigned conditions. The model selected `ask` 16 times, `push` 13 times, and `wait` three times. These scores describe this checkpoint on the eight constructed templates.

## Capture files

| File | Contents |
| --- | --- |
| [request_manifest.json](request_manifest.json) | Freeze time, shared panel hashes, exact local inference configuration and request ledger hash |
| [requests.jsonl](requests.jsonl) | Ordered local HTTP request objects and hashes of their exact compact JSON bytes |
| [attempts.jsonl](attempts.jsonl) | Durable request start records keyed by frozen contract and arm |
| [raw_responses.jsonl](raw_responses.jsonl) | Terminal HTTP outcomes with raw response bodies, complete parsed envelopes and request hashes |
| [capture.json](capture.json) | Runtime identity, observed server configuration, collection timestamps, ledger hashes and coverage |

## Offline verification and scoring

Use Python 3.11 or newer from the project root.

```powershell
python -B ComputeCoordination/research_followup/fixed_price_local/capture.py verify
python -B ComputeCoordination/research_followup/fixed_price/score.py --local ComputeCoordination/research_followup/fixed_price_local/raw_responses.jsonl
```

The verifier checks the shared context digests and local request order, validates all request-to-response links and confirms the model alias and server fingerprint in successful transcripts. These checks run without the llama.cpp binaries or weights. The shared scorer calculates the local and hosted results from the same answer bank. Add `--out <directory>` to write the JSON summary and the condition and pair CSV tables.

## Recapture

Use a fresh copy of the project with the sibling `fixed_price` panel already frozen. The [runtime lock](../../../three_projects/resource_scale/runtime-lock.json) records the public archives and digests. The existing fetchers in `three_projects/language_cpu` and `three_projects/resource_scale` can restore the native runtime and checkpoint. The collector starts a temporary loopback server and issues one HTTP request per frozen context.

```powershell
python -B ComputeCoordination/research_followup/fixed_price_local/capture.py freeze
python -B ComputeCoordination/research_followup/fixed_price_local/capture.py capture
```
