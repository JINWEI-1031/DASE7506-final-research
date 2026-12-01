# DASE7506 final research

[Read the paper](replication/manuscript.pdf) · [Reproduction guide](replication/README.md)

This branch contains the current paper and its required evidence. The unrelated historical studies are archived in the [pre-cleanup snapshot](https://github.com/JINWEI-1031/DASE7506-final-research/tree/b996aef7e7040189b275cf0a6e6b17f349bc4973).

With Python 3.11 or later:

```sh
cd replication
python -B reproduce_paper.py
```

The default replay runs offline using frozen contracts, original model responses and host timing records. It makes no API calls and needs no API key or model weights. `--suite full` adds the retained Appendix A priority and quote-extraction checks. See the guide for optional PDF validation.
