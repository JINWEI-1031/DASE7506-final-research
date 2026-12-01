# Local Qwen on the frozen coordination panel

Qwen2.5-1.5B-Instruct Q4_K_M reruns the 48 main-panel messages in exactly the frozen order recorded for the Qwen cloud request ledger. The model receives the system prompt and snapshot only. The scorer reads the sealed answer bank after capture. One template contains four paired conditions. The 12 templates comprise eight notice templates and four tariff templates.

The generic JSON-object run preserves the original message text, temperature 0, 96-token cap, and JSON-object constraint flag. The action-schema run uses the same message bytes and an output grammar containing only the required `action` field with that row's two legal values. Specification and ordered request-body hash were saved after seeing preliminary generic output and before opening the schema response file. Both scored runs use the exact previously archived checkpoint and llama.cpp b12864 CPU engine with four threads, one slot, seed 7506 and 2,048 context tokens. An initial schema attempt shared a Windows loopback port with another local process and was excluded in full. The scored schema rerun restarted from the first request on its own port. The generic run completed all 48 assigned requests before the runner's queued optional variants were stopped to free compute for the schema experiment.

The strict parser requires a normal stop and exactly one key named `action` containing a legal string. Top-level JSON objects containing extra fields and duplicate keys remain visible in raw output and fail the strict parser. The format sensitivity analysis accepts extra fields, or a single Markdown code fence, if there is still exactly one unambiguous legal top-level `action` in a normally stopped response. It rejects duplicate action keys and does not repair truncated output. Strict and sensitivity scores both retain the assigned-corner denominator. Mean regret uses extractable actions only, and signed notice interaction uses complete four-corner templates only. `E`, `W`, and `?` denote the early action, waiting, and a missing or ineligible action in arm order `00`, `01`, `10`, `11`.

The fallback sensitivity fills every ineligible action with `wait` or with the alternative legal early action and recomputes accuracy and mean regret over all assigned corners. A partial-identification interval gives the smallest and largest counterfactual regret and correct-action count if each unavailable action could have taken either of its two legal values independently. The first-legal baseline takes the first entry in each frozen prompt's visible action list as its sole input.

The reversed-enum condition keeps the original visible order in every prompt and reverses the two legal values only in the action response schema. Its ordered request-body hash was saved before collecting any reversed-enum response. The comparison pairs the two schema conditions on contract and corner, recording action changes, changes in correctness, and differences in mean regret over shared eligible pairs.

The exact checkpoint was previously used for workload priority classification and scripted MAMUBench dispatch in `round3/external`. The earlier extraction benchmark used Qwen2.5 0.5B, 1.5B, and 7B Q4_K_M checkpoints to extract structured quotes in `three_projects/resource_scale` and `three_projects/resource_seven`. The earlier paired authorization benchmark is documented in `round3/intent`. Each benchmark assesses a different task, so the present tick-0 action scores use only the frozen coordination panel.

## Results

| Condition | Eligible actions | Correct assigned corners | Fully correct templates | Mean regret among eligible actions |
|---|---:|---:|---:|---:|
| Generic JSON, strict parser | 0/48 | 0/48 | 0/12 | — |
| Generic JSON, relaxed parser | 45/48 | 20/48 | 1/12 | 0.471978 |
| Action schema | 48/48 | 22/48 | 1/12 | 0.450358 |
| Action schema, reversed enum | 48/48 | 22/48 | 1/12 | 0.450358 |
| First action in the visible list | 48/48 | 24/48 | 0/12 | 0.424017 |
| Always wait | 48/48 | 28/48 | 0/12 | 0.458700 |
| Always communicate early | 48/48 | 20/48 | 0/12 | 0.435008 |

The generic JSON mode produced 45 legal actions accompanied by extra fields, two objects with duplicate `action` keys, and one truncated response. Every extractable relaxed action agrees with the corresponding action-schema decision. The action schema supplies decisions for the remaining three corners, two of them correct. Under the relaxed generic parser, waiting on invalid outputs scores 22/48 with mean regret 0.458538, while early communication on invalid outputs scores 21/48 with regret 0.460946. Possible legal actions at the three invalid corners yield a range of 20–23 correct corners and mean regret from 0.442479 to 0.477004. Every action-schema response passed the strict parser, so both fallback policies return its original scores.

Reversing the response-schema enum changed zero of 48 paired actions. The original and reversed conditions have identical accuracy, template outcomes, and regret. A workspace interruption paused the reversed-enum run after 36 captured responses. The runner verified and retained the saved prefix, then collected the final 12 responses with the same command, weights, executable and decoding settings. Its capture metadata records both sessions and the saved prefix hash.

## Offline scoring

From the project or replication root, with the adjacent `blinded_models` frozen request and answer files present:

```powershell
python -B ComputeCoordination/research_followup/local_qwen_paper/score.py
```

Raw JSONL ledgers contain the exact local request, linkage to the original frozen request and the complete server response. Scores include raw capture SHA-256, file checksums for requests and answers, parser eligibility, stratum and template summaries, and corner-level oracle comparison. The capture JSON files contain the command, executable and weights digests, runtime properties, and execution dates. The runtime and pretrained weights are available through the existing `three_projects/resource_scale/runtime-lock.json` and its fetch script.
