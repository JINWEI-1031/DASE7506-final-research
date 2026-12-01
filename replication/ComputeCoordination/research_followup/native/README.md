# Can advance information help without an injected release delay?

In 48 randomized single-CPU Windows blocks with a competing process, an executable advance quote produced 47 timely target completions versus 34 with a same-size inert advance quote. The paired difference was **+27.1 percentage points**, with a conservative 95% interval of **+5.2 to +43.9**. Thirteen blocks favored executable information and none favored the inert message (two-sided paired randomization p = 0.000244). The observed difference meets the prespecified 10-point threshold, though the interval still includes effects smaller than ten points. No quote release delay was added.

The baseline sends the same early frame and fallback, on the same schedule, but the early frame does not permit execution. Each arm transmitted 263 application-layer offer bytes; fallback alone transmitted 133. All six treatments ran once in each of 48 blocks, yielding 288 trials. The client, ledger, FIFO worker and competitor had affinity restricted to logical CPU 7 on the same eight-logical-CPU Windows host. In a quiet trial the competitor waited. In a competing trial it executed independent PBKDF2 work. The target and original owner performed real, digest-verified tasks with deadlines of 75 and 83 ms. The plan, code and inherited protocol were hashed before capture.

| CPU condition and arm | Target on time / 48 | Owner on time / 48 | Both on time / 48 | Timely jobs / 96 |
| --- | ---: | ---: | ---: | ---: |
| Competitor, executable advance | 47 | 44 | 44 | 91 |
| Competitor, inert advance | 34 | 38 | 34 | 72 |
| Competitor, fallback only | 29 | 36 | 29 | 65 |
| Quiet, executable advance | 48 | 48 | 48 | 96 |
| Quiet, inert advance | 39 | 43 | 39 | 82 |
| Quiet, fallback only | 43 | 45 | 43 | 88 |

Under contention, the equal-weight number of timely jobs per trial improved by 0.396 (paired block-bootstrap 95% interval 0.167 to 0.646). The corresponding change in the probability that both jobs finished on time was +20.8 points (conservative interval −1.7 to +39.3). Original-owner on-time probability alone changed by +12.5 points (−12.4 to +35.1). The secondary endpoints value each timely completion equally and exclude economic, byte and energy costs. The two exhaustive binary proportions and the count use the same underlying paired outcomes.

With the competitor waiting, the target advantage over the inert quote was +18.8 points (conservative interval −0.8 to +34.6). The difference in advantages between the competing and quiet conditions was +8.3 points (paired bootstrap −8.3 to +25.0). An interaction with CPU competition remains unresolved. The exact paired randomization p-values and conservative marginal-probability intervals answer different inferential questions and need not agree at the 5% threshold.

Median time from trial origin to target adjudication under contention was 31.4 ms with an executable advance, 70.1 ms with an inert advance and 69.6 ms with fallback alone (quiet-arm medians were 33.3, 67.3, and 66.8 ms respectively). The competing process completed a median of 248.5, 249 and 261 PBKDF2 batches in these three competing arms. Fallback release lateness and all timing quantiles are in the machine-readable summary.

**Scope.** The result shows a timing benefit under the specified affinity, workload and deadlines on one host. All 48 blocks ran consecutively. Load, time on the host and carryover may affect the transportability of the interval estimates. The equal-format control addresses traffic size and scheduled delivery of the early frame. The 40 ms gap between early and routine release remains a protocol assumption. The earlier near-ceiling unrestricted-CPU measurements and the new pinned single-CPU setting represent different scheduler configurations. Neither run samples independent production clusters.

## Inspect and reproduce

From this directory the archived scoring run requires Python 3.11, NumPy 1.26.4 and SciPy 1.10.1. The two inherited modules are `../../depth_study/live/run.py` and `../../depth_study/live/freeze.py`. Fresh capture uses the Python standard library. Affinity support is required; the recorded platform is Windows 10. Set up a clean environment with `python -m pip install numpy==1.26.4 scipy==1.10.1`.

```sh
python -B analyze.py recorded recomputed
python -B capture.py fresh_recorded
python -B analyze.py fresh_recorded fresh_results
```

Archive scoring checks the compressed stream hash, complete prospective schedule, all 576 workload proofs, actual process placement, treatment balance, timing-based adjudication, quote eligibility, release times, and matched offer sizes for every paired block. Rerunning fresh acquisition yields new elapsed times and outcomes. Existing capture folders are preserved by the collector. See [design](PLAN.md), [pre-capture freeze](recorded/freeze.json), [raw frames](recorded/frames.jsonl.gz), [trial-level data](results/trials.csv), and [full results](results/summary.json).
