# Local tariff intervention on the fixed-price templates

The probe uses the layout-0 low- and high-rescue conditions from each of the eight original templates. It pairs the 16 archived Qwen2.5-1.5B-Instruct Q4_K_M decisions with 16 new decisions. The new low-rescue condition reduces the fixed charge per packet to 70% of its original value. The new high-rescue condition raises it to 130%. Both prices are rounded to the nearest 0.001 utility unit, with ties to even. The forecast and the rest of each request remain identical, including the single-field output instruction and the order of forecast rows. The exact oracle reverses in all 16 pairs. The smallest absolute new utility margin is 0.240 utility units.

| Rescue probability | Original packet price | Changed packet price |
| --- | --- | --- |
| Low | Wait | Early at the reduced price |
| High | Early | Wait at the raised price |

The changed prices alone can identify all 16 new oracle actions for a template-aware rule. The combined four-condition design includes two original observations with the same price and opposite optimal actions. A rule keyed by exact price can therefore score at most 3/4 per template, or 24/32 overall. The rule that buys early when the smaller rescue-cell probability exceeds 0.10 is fixed across each price pair. Its diagnostic score is reported alongside the model's score.

The original-price decisions were collected first, during the primary local run from 13:29:04 to 13:33:30 UTC on December 1, 2026. The changed-price session ran from 13:40:59 to 13:43:02 UTC that day with the same frozen checkpoint, llama.cpp build, CPU settings and decoding configuration. Collection period coincides with the original or changed price, so the comparison cannot isolate effects of period or server session. These are the same eight templates used in the main panel. Interpret the probe as conditional evidence about these templates and report it separately from the main panel.

## Results

All 16 new requests returned HTTP 200 with a scorable action. All 16 archived actions were also scorable.

| Conditions | Model correct | Small-cell rule correct | Mean model utility loss |
| --- | ---: | ---: | ---: |
| Original prices | 9/16 | 16/16 | 0.152602 |
| Changed prices | 8/16 | 0/16 | 0.279063 |
| Combined | 17/32 | 16/32 | 0.215833 |

The model switched in the correct direction in 1/16 price pairs. It switched from `push` to `wait` for the high-rescue condition of J06 when the packet price increased. Of the other 15 pairs, 12 retained early communication and three retained `wait`. All eight templates had four scorable actions. Zero had all four actions correct.

## Archive and offline replay

| File | Contents |
| --- | --- |
| [PROTOCOL.md](PROTOCOL.md) | Frozen design, missingness rule and outcomes |
| [request_manifest.json](request_manifest.json) | Freeze timestamp, source and implementation hashes, runtime and request order |
| [pairs.jsonl](pairs.jsonl) | Exact original and changed request bodies and hashes, oracle actions and rational utility margins |
| [requests.jsonl](requests.jsonl) | Exact ordered request payloads for the 16 new calls |
| [attempts.jsonl](attempts.jsonl) | Durable start times and request bindings for the new calls |
| [raw_responses.jsonl](raw_responses.jsonl) | Complete terminal HTTP outcomes and unchanged response bodies for the new calls |
| [capture.json](capture.json) | Actual run metadata and archive checksums |
| [results.json](results.json) | Group and template results with exact-price and small-cell rule baselines |
| [conditions.jsonl](conditions.jsonl) | Per-condition price, exact margin, parser status, action, oracle and loss |

From the project root, verify the archive and regenerate both scored files into an independent directory. Verification regenerates the pairs and confirms their hash, recomputes the exact utility margins, checks the original archive bindings, and verifies all new HTTP outcomes. The offline commands use Python 3.11 or newer and the adjacent frozen archives.

```powershell
python -B ComputeCoordination/research_followup/fixed_price_tariff_probe/study.py verify
python -B ComputeCoordination/research_followup/fixed_price_tariff_probe/study.py score --out tariff_probe_replay
```

To recapture in a fresh copy with the original local archive and runtime assets in place, run `study.py freeze`, then `study.py capture`. The study uses one local HTTP attempt per changed context.
