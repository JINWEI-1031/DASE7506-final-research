# Appendix A priority-decision evidence

This paper-focused snapshot retains the Qwen priority-decision probe: 32 recorded classifications, 16 matched inputs with one changed classification, and 24 episode readouts. The seeds replay recorded decisions and are not additional independent model judgments.

`recorded/qwen/` contains compact decisions, episode readouts and cell means. Original per-episode evidence is under `round3/external/model_results/` relative to the replication root. License and third-party notices are retained.

From `replication/`, check this evidence using the Python standard library:

```sh
python -B ComputeCoordination/research_followup/paper_data_audit/verify_mamubench_probes.py
```

The same check is included in `python -B reproduce_paper.py --suite full`.

The separate scripted comparison and unrelated SOL probe are outside the current paper. Their evidence and adapter remain in the [pre-cleanup snapshot](https://github.com/JINWEI-1031/DASE7506-final-research/tree/b996aef7e7040189b275cf0a6e6b17f349bc4973/replication/ComputeCoordination/supplements/mamubench).
