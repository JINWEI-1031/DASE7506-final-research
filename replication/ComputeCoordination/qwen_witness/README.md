# Qwen packet timing witness

This supplemental, post hoc replay examines a single case from a prior Qwen experiment. The case is `holdout:sequential_receiver_need:00`, using `targeted` with the `low` budget and recorded Qwen2.5-1.5B-Instruct Q4_K_M outputs. It is outside the original 6,144-run study. Ticks are discrete simulator event times. The witness provides no estimate of wall-clock latency or of how often this effect occurs.

| Delivery schedule | Ordinary reply arrival | Transfer order arrival | Ledger decision | Gross value | Handoff cost | Net value |
|---|---:|---:|---|---:|---:|---:|
| Recorded baseline | 5 | 10 | Accepted | 53 | 9 | 44 |
| Ordinary reply delayed by 3 ticks | 8 | 10 | Accepted | 53 | 9 | 44 |
| Transfer order delayed by 2 ticks | 5 | 12 | Accepted | 53 | 9 | 44 |
| Transfer order delayed by 3 ticks | 5 | 13 | Rejected | 0 | 0 | 0 |

The delayed ordinary reply still arrives before the receiver's revision at tick 9. The transfer order is sent at tick 9 in every arm and requests the same three slots under the same ownership and authorization revisions. The first requested slot starts at tick 13. At that tick the simulator processes the slot start before packet delivery, so the ledger rejects the whole order and leaves the allocation at `AAAA`. Net value is gross value minus handoff cost. Communication charges are a separate metric in the archived results.

## Replay

Run from the `ComputeCoordination` repository root with Python 3.11 or later. The replay uses the standard library and the four captured responses supplied in this folder. It requires no model weights, network connection or credentials.

```console
python -B qwen_witness/replay.py --out qwen_witness_replay.json
python -B -m unittest discover -s qwen_witness -p test_witness.py
```

`expected.json` contains the reference bytes for the four complete traces and their scored outcomes. The test also runs the CLI in a fresh process using a copy of this folder with a different working directory.

## Evidence and checks

- `fixtures/baseline_trace.json` preserves line 1201 from the decompressed `three_projects/resource_seven/paired/traces.jsonl.gz`. `fixtures/baseline_metrics.csv` preserves the corresponding archived score row and its header.
- `fixtures/case.json` contains the frozen truth notices, starts, initial owners, slot costs and base transport latency. `fixtures/capture.jsonl` contains the four original capture rows matched by prompt hash.
- `freeze.json` identifies the source lines, source file SHA-256 digests and captured model identity. Bundled file digests use LF-normalized text. Capture logs retain their original fields, including historical inference timings that the witness does not use.
- `engine/` carries the original discrete-event simulator, language parser, independent scorer and the `VersionPushRun` class used by the archived run. Local import paths make the simulator self-contained. The scoring copy accepts an optional actual-arrival tick for the independently matched transfer order and keeps the original ledger and scoring rules.
- The probe requeues at most one already-sent packet with its original action, payload and send time. All other packets keep their original delivery latency. The ledger's receipt follows the actual commit decision and records the rejection when the order arrives too late. The baseline must reproduce the archived event sequence and every value in the archived score row. Each arm separately checks send/receive pairing, ledger authority, slot starts, assignment and gross value less handoff cost.
