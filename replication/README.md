# When Is an Early Quote Worth Sending?

This replication accompanies an English course paper on timing information and guarded compute handoffs. The [PDF](manuscript.pdf) and [Markdown source](manuscript.md) contain the same text.

## Reproduce the results

Run these commands from the repository root with Python 3.11.4. The default replay checks file hashes and recalculates the paper's results from the included records using the Python standard library. It writes to a new output directory and uses no hosted services, model weights, or credentials.

```sh
python -B reproduce_paper.py --suite paper
```

The full replay adds the historical evidence with pinned NumPy and SciPy. PDF verification also needs the pinned rendering libraries. Install the dependencies before replay. The checks themselves run locally.

```sh
python -m pip install -r requirements-full.txt -r ComputeCoordination/paper/typeset_revision/requirements.txt
python -B reproduce_paper.py --suite full --check-pdf --out full_replay_logs
```

Use `--suite verify` for inventory hashes alone. The [manifest](evidence_manifest.json) records the frozen source and PDF hashes. The two scoring suites replay the fixed-price panel, its local tariff probe, the native timing outcome, and the historical selection and model results. The fixed-price scorer also checks that the primary JSON and CSV outputs and the independent audits match the recorded artifacts byte for byte.

## Evidence

| Topic | Location |
| --- | --- |
| Fixed-price joint-forecast study | [Design, requests, hosted responses and scoring](ComputeCoordination/research_followup/fixed_price), [local responses](ComputeCoordination/research_followup/fixed_price_local) and [independent checks](ComputeCoordination/research_followup/fixed_price_audit) |
| Follow-up tariff intervention | [Paired local decisions, ledger and scoring](ComputeCoordination/research_followup/fixed_price_tariff_probe) |
| One-host timing experiment | [Capture protocol and recorded timing frames](ComputeCoordination/research_followup/native) |
| Historical causal simulation and model evaluations | [Core benchmark](ComputeCoordination/core), [expanded experiments](ComputeCoordination/depth_study), [DeepSeek responses](ComputeCoordination/deepseek_experiment), [follow-up evidence](ComputeCoordination/research_followup) and [historical local inference](three_projects) |
| MAMUBench scripted supplement | [Replay guide and archived readouts](ComputeCoordination/supplements/mamubench), [MIT license](ComputeCoordination/supplements/mamubench/LICENSE) and [third-party notices](ComputeCoordination/supplements/mamubench/THIRD_PARTY_NOTICES.md) |

Raw external workload logs are optional. [SDSC and HPC2N](ComputeCoordination/research_followup/trace_transfer/README.md) and [Azure](ComputeCoordination/research_followup/azure_queue/README.md) document the exact releases and SHA-256 hashes. For raw reconstruction, supply downloaded files with `--sdsc PATH --hpc2n PATH --azure PATH` to the full suite. The [Qwen runtime lock](three_projects/resource_scale/runtime-lock.json) identifies the llama.cpp CPU build and GGUF weights for optional fresh inference.

To render a new copy locally, install the pinned rendering libraries above and use an installed Microsoft Edge or Chromium. The build uses Times New Roman and Arial or the Liberation equivalents. PDF bytes can differ across browser releases and font installations.

```sh
python -B ComputeCoordination/paper/typeset_revision/render.py manuscript.md --out rendered.pdf
```
