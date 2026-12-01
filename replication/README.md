# Paper-focused replication

The manuscript is revision 13: 8 main-text pages plus references and appendices. This snapshot retains the code, frozen inputs, raw replies, logs and reference results needed for the current paper. Older policy studies, duplicate readable datasets and hundreds of unrelated provider-cache files are outside this branch's latest tree.

## Run offline

From this directory (`replication/` in a clone), use Python 3.11 or later:

```sh
python -B reproduce_paper.py
```

No credentials, hosted services, model weights or network access are needed. The command checks every retained evidence hash, reconstructs main scoring outputs, verifies fixed-price request-response bindings, audits the fee intervention, replays the transfer timing checks and recalculates host outcomes. It writes to a new `paper_replay_logs/` directory; use `--out PATH` for another new location.

```sh
python -B reproduce_paper.py --suite full --out appendix_replay_logs
```

`full` adds the Appendix A Qwen priority/episode checks and held-out 0.5B/1.5B/7B quote extraction. It does not run unrelated early policy experiments. `--suite verify` checks file hashes alone.

## Evidence map

| Paper result | Retained directory |
| --- | --- |
| Notification and tariff decisions | `ComputeCoordination/research_followup/blinded_models/` |
| Fixed-price decisions, resumed hosted records and local outputs | `ComputeCoordination/research_followup/fixed_price/`, `fixed_price_local/`, `fixed_price_audit/` |
| Local fee intervention | `ComputeCoordination/research_followup/fixed_price_tariff_probe/` |
| Transfer bank, corrections and targeted price probe | `ComputeCoordination/research_followup/reviewer_transfer/` |
| Parser, wording and numerical controls | `ComputeCoordination/research_followup/local_qwen_paper/`, `prompt_clarity/`, `decision_support/` |
| One-host trial and raw timing frames | `ComputeCoordination/research_followup/native/` |
| Appendix A priority records | `round3/external/model_results/`, `ComputeCoordination/supplements/mamubench/recorded/qwen/` |
| Appendix A model-size extraction controls | `three_projects/resource_scale/`, `three_projects/resource_seven/`, required `three_projects/resource/` sources and frozen inputs |
| Source dependencies locked by the primary design | Three modules in `ComputeCoordination/deepseek_experiment/` and source-only `depth_study/model_information/` |

Some original capture metadata lists historical sources. Those records are retained unchanged as provenance. The full historical workspace and the former broader `--suite full` workflow remain available at the [pre-cleanup commit](https://github.com/JINWEI-1031/DASE7506-final-research/tree/b996aef7e7040189b275cf0a6e6b17f349bc4973). To run that workflow, use a separate checkout of that commit. The current commands above cover the current manuscript.

## Optional PDF check and rendering

```sh
python -m pip install -r ComputeCoordination/paper/typeset_revision/requirements.txt
python -B reproduce_paper.py --check-pdf --out pdf_checked_replay
python -B ComputeCoordination/paper/typeset_revision/render.py manuscript.md --out rendered.pdf
```

PDF checking uses the pinned rendering libraries. Creating a new PDF also needs Edge or Chromium and the documented fonts. The checked-in PNG is sufficient for rendering; rebuilding the figure from `figures/make_timeline.py` additionally needs Matplotlib.

Fresh hosted inference requires the provider credentials. Fresh local inference needs the pinned Qwen weights and llama.cpp runtime. Fresh host trials need the documented Windows setup. New acquisitions can differ from the archived results. The default replay does not launch them.
