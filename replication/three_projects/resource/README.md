# Renegotiating shared CPU reservations after private updates

Two cooperative users start with a finite allocation of four CPU time slots. Each sees their own private reservation notice. The protocols use parsed quotes and the public ledger to decide whether to transfer future slots. The independent scorer reconstructs completed value from the authorized assignments and the private reference state at each start. A separate pilot dispatches real CPU jobs using selected allocation traces.

## Reproduce the rule experiments

Use Python 3.11 or later from this directory. The experiments use only the standard library. The synthetic data is shipped in `data/holdout.jsonl` and its registered inputs are hashed in `data/freeze.json`. No download, model, API key, or GPU is required. Commands work with `python` or, on systems that install Python 3 under that name, `python3`.

```sh
python -B scenarios.py --split holdout --out reproduction/regenerated.jsonl
python -B run.py --data reproduction/regenerated.jsonl --manifest data/freeze.json --out reproduction/holdout
python -B run.py --data data/holdout.jsonl --manifest data/freeze.json --out reproduction/holdout --verify-only
python -B cache_audit.py --data data/holdout.jsonl --manifest data/freeze.json --out reproduction/cache_audit
python -B run.py --split dev --out reproduction/dev
python -B run.py --split dev --out reproduction/dev --verify-only
python -B scoped.py --out reproduction/scoped_authorization.json
python -B cpu_demo.py --traces reproduction/dev/traces.jsonl --out reproduction/cpu_dispatch.json
```

The development set has 64 cases across 8 scenario families. The holdout set has 96 cases across 12 different scenario families and uses two disjoint wording templates. The authors specified all the synthetic families before reviewing holdout results. The independent scorer reads labels and reconstructs actions from the saved trace. Policies and the model parser receive no reference quote or outcome label. This is a held-out synthetic comparison with a separate verifier.

`run.py` writes per-case `cases.csv`, parsing accuracy in `parsing.csv`, group averages in `means.csv`, family-clustered paired intervals in `paired.csv`, `summary.json` and `traces.jsonl`. The primary endpoint is the total realized value across both users less incurred handoff costs. Next report protocol messages, rejected transfers, original holder loss and transfers of started slots. Original holder loss sums the counterfactual realized values on slots originally allocated to a user and ultimately run by the other user. `ledger_cost` accounts for communication separately from the primary endpoint. The bootstrap averages within family before resampling the families. It describes variation across these authored families.

## Frozen holdout results

| Regime | Targeted net value | Local rebid net value | Targeted packets | Local rebid packets |
| --- | ---: | ---: | ---: | ---: |
| Low | 32.979 | 31.677 | 3.229 | 3.896 |
| High | 32.979 | 31.677 | 3.229 | 3.896 |
| High with public revisions metered | 32.479 | 31.177 | 3.083 | 3.667 |

The mean net-value difference is +1.302 units with a family-clustered 95% bootstrap interval of [0, 3.906]. All of that gain came from the `shift_with_busy_channel` family. The targeted protocol skipped an early exchange, then transmitted a new authorization that the recipient could use when its need changed. Local rebidding reused an earlier quote and delayed sending the new authorization, so its transfer request missed the near slot. In the other 11 families net value tied. The targeted protocol sent 0.667 fewer packets in the low and high regimes, 95% interval [−1.167, −0.167]. It sent 0.583 fewer packets with public revisions metered, interval [−1.083, −0.167]. Each regime had 32 case-level Pareto improvements and 64 ties. Decision placement with the same relay and rule yielded the same outcomes and byte counts. A coordinator or local rebidding protocol with proactive cache refresh can potentially remove the observed value gain.

In the low regime, disabling partial grants reduced net value from 32.979 to 28.198. Reusing stale quotes reduced it to 30.792 and caused eight rejected orders. Disabling the live cache reduced it to 31.677. No accepted policy transfer moved a started slot. The result supports selective messaging and fresh grant reuse for these synthetic schedules.

The cache audit was designed after inspecting the holdout trace. It gives both policies the same direct versioned publication rule, metering every standalone quote push and reusing the quote payload of a same-round direct query when one is sent. With that rule both policies tie on net value in every case. The targeted rule still uses 3.813 versus 4.146 packets and 379.82 versus 420.49 bytes under the low and high regimes. The resulting packet difference is −0.333, with a family-clustered interval of [−0.583, −0.083]. With metered revisions the packet difference is −0.250, interval [−0.500, 0]. The observed value advantage depends on the original cache propagation rule.

## Conditions and controls

At each tick the environment ingests new private notices, locks and starts due slots, then delivers packets and triggers new rounds. Both users can initiate exchange. A quote carries slot values, including an unavailable flag, a cumulative transfer maximum for its latest revision, a minimum number of usable future slots to retain and an inclusive authorization expiry. The owner may authorize a slot only before its start. Each direction of a handoff consumes that donor's revision-specific quota. An atomic handoff validates both revisions, expected owners, quota, retention, availability and deadlines independently of the parsed quote. Utility at a start uses the most recent reference state. No transfer creates additional compute time.

All online policies have the same total packet and byte caps within a regime. Packet accounting includes the sender, request, reply, order and any delivered confirmation sent by the ledger. All protocol packets take the case's configured one-way latency. The exogenous revision notice carries supplier identity and version only. The low and high regimes expose that signal immediately at no budget charge. `high_revision_metered` also accounts for each public revision once when checking capacity for a new protocol packet. Exogenous notices still arrive if the allocation channel has spent its budget. `all_messages`, `public_notices`, `public_bytes`, and `cost_with_public_notices` expose the total accounting. Private notices are common inputs, with each user's parser invocations and model tokens recorded separately from messages. Bytes refer to compact serialized envelopes with single-character participant IDs. The counterfactual price per packet is 0.05 in the low regime and 0.35 in the high and metered regimes. The low and high regimes also use different packet and byte caps.

| Policy | Rule |
| --- | --- |
| `targeted` | A user with an update sends its own structured quote and asks the other user only when the public value cap, its local quote and commit time allow a positive gain. It prefers a matching cached counterpart quote and skips repeats with the same local state. |
| `local_rebid` | Same two-party handshake, exact allocation, cache, public metadata, deadlines and budget. Any update starts a round regardless of the local gain bound or repeated state. This is the primary comparator. |
| `full_rebid` | At each update the coordinator sends one query to each user and chooses the exact valid batch from both responses. |
| `incremental_rebid` | The updated user pushes its structured quote to one coordinator, which queries the missing or stale counterpart quote. |
| `leader_value_expiry` | User A performs the incremental coordination using its own current quote and requests the other quote as needed, ranking feasible allocations by net value and enforcing expiry. |
| `placement_equivalence` | Move the same final decision function to the coordinator designation in the targeted relay. The relay retains the same quote access and messages. This is a controlled placement equivalence, while `incremental_rebid` and `full_rebid` cover communication to a separate coordinator endpoint. |
| `no_renegotiation` | Keep the original allocation. |
| `budget_periodic` | Run full rebidding every six ticks with the same regime budget. |
| `target_no_partial` | Allow a donor to transfer its entire remaining future allocation or retain it. |
| `target_no_refresh` | Allow a cached stale quote in policy selection and keep the independent ledger checks. |
| `target_no_cache` | Ask for a fresh counterpart quote at every admissible event. |

The offline bound sees all future private state and can enumerate legal sequences at zero communication latency and cost. It enforces start locks, quota, retention, availability and expiry. The environment models honest users with numeric additive task values. Template notices use semi-structured English. An exact parser on these templates establishes a mechanism baseline on controlled inputs. The simulation does not measure strategic behavior, privacy against inference from disclosed numeric quotes, or the causal effect of a leadership prompt in MAMUBench.

The scoped authorization probes compare matched public ledgers while varying specific authorized slots, confirmation, availability and expiry. `scoped.py` reports the proposed action and the independent ledger's verdict separately. They are a separate module from the primary value and communication comparison. `cpu_demo.py` replays two main development traces and two of these probes, launching sixteen short deterministic PBKDF2 jobs in child processes. Each pilot slot gets a test job to check ownership, including slots with zero synthetic task value. The script verifies single-logical-CPU affinity, ownership, job order, completion receipts and hashes. The Windows and Linux affinity paths require OS support. The pilot checks execution and allocation boundaries. It does not estimate production latency or throughput.

## Optional model frontend

The bundle includes 39 unique observed predictions from Qwen2.5-0.5B-Instruct in Q4_K_M quantization on a CPU llama.cpp server. `data/qwen25_05b_runtime_lock.json` records model and server versions and hashes. The replay runs offline and requires neither the model weights nor the server. To run the saved responses on the frozen benchmark, use these commands.

```sh
python -B run.py --data data/holdout.jsonl --manifest data/freeze.json --backend replay --replay data/qwen25_05b_cpu_replay.jsonl --out reproduction/qwen25_holdout
python -B run.py --data data/holdout.jsonl --manifest data/freeze.json --out reproduction/qwen25_holdout --verify-only
```

The Qwen replay returned a valid schema for 364 of 400 held-out notice instances and a fully correct quote for 48. Across 30 unique held-out prompts, these counts were 28 and 4. Quota, retention and expiry matched the reference whenever the schema was valid. Slot-value extraction was the failing field. With the Qwen frontend, targeted rerouting scored 22.792 versus 22.188 for local rebidding with 2.333 versus 3.083 packets in the low regime. Each attempted four transfers that the ledger rejected. The rule frontend's corresponding targeted score was 32.979.

To regenerate model responses locally, obtain the binaries and weights named in the runtime lock, verify their SHA-256 digests, and start the locked llama.cpp server. Substitute the executable and model paths below. The constrained capture uses a four-slot grammar, temperature zero, seed 7506 and an output cap of 100 tokens.

```sh
llama-server --model qwen2.5-0.5b-instruct-q4_k_m.gguf --alias Qwen2.5-0.5B-Instruct-Q4_K_M --host 127.0.0.1 --port 8756 --parallel 1 --threads 2 --threads-batch 2 --n-gpu-layers 0 --ctx-size 2048 --no-warmup
python -B qwen_capture.py --out reproduction/qwen25_recaptured.jsonl
```

The online backend accepts an explicit OpenAI-compatible chat completions URL and served model name. It sends one private notice and a fixed parsing prompt per distinct request. For authenticated servers, set `RESOURCE_MODEL_API_KEY` in the environment. The experiment records model outputs and reported token usage in the optional replay file. Requests are then shared across policies, while results include the per-policy number of equivalent private parser invocations.

```sh
python -B run.py --data data/holdout.jsonl --manifest data/freeze.json --backend http --endpoint http://127.0.0.1:8080/v1/chat/completions --model local-model --capture reproduction/parser_responses.jsonl --out reproduction/model
python -B run.py --data data/holdout.jsonl --manifest data/freeze.json --backend replay --replay reproduction/parser_responses.jsonl --out reproduction/model_replay
python -B run.py --data data/holdout.jsonl --manifest data/freeze.json --out reproduction/model_replay --verify-only
```

Replay identity hashes the fixed prompt, slot count and exact notice text. Every distinct request needs a record containing `request_sha256`, `response`, optional `model`, `input_tokens` and `output_tokens`. Bad model output abstains and is scored separately from legal action. Live inference wall time is outside the simulated packet clock. This is an evaluation of the language frontend plus a deterministic policy. It does not reproduce an experiment with a proprietary frontier model.
