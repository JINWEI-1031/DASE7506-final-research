# Dependence-sensitive quote decisions

At the main stable-law holdout, the joint model gained 0.013817 utility units per contract over the validation-selected hazard rule, with 95% paired seed-cluster interval −0.000972 to 0.029392. The registered stable utility endpoint was inconclusive. Joint timing log loss was 2.4760 against 3.2732 for independently combined marginal forecasts. Reversing the historical site associations while retaining all displayed marginal probabilities made the frozen joint policy lose 0.037201 utility units per contract relative to the independent forecast. The sharp marginal bounds certified 2,818 wait and 179 early decisions, leaving 843 of 3,840 cases ambiguous in each population. The analytic witness behaves identically on public marginals and provides paired early-minus-wait expected utilities from −0.470 to +0.323 over admissible couplings.

The separately frozen calibration replication confirmed both directions of the prediction result. Relative to independence, the frozen fit reduced joint log loss by 0.819511 [0.760885, 0.877757] under stable dependence and increased it by 0.901431 [0.878205, 0.924403] under swapped dependence. Rescue Brier loss moved in the same direction. The replication's secondary realized utility contrast against hazard was +0.014956 [0.003031, 0.027188] under stable dependence and −0.021906 [−0.037230, −0.007267] under swapped dependence. These are two synthetic cohorts with separate scopes and intervals.

Complete logs require seeing the early and fallback timing paths, authorization and revision. A wait-only record cannot supply those early timing observations. Fitting allocates probability mass among rank cells compatible with each logged event tuple and repeatedly rakes the resulting table to the advertised marginal probabilities. This is a marginally constrained estimator using iterative responsibilities and projections. Training 3,072 probes costs 2,042.88 in added transfer charges. The validation panel used by both the joint and hazard rules costs 1,021.44 more. With the primary point estimate, the extra transfer budget against a validation-only hazard rule takes 147,851 eligible contracts to recover. The upper confidence limit on per-contract improvement gives at least 69,505 contracts and the interval crossing zero gives no finite worst-case payback. Prices, complete logs and the test mix are assumed. Excluding probe-induced trade value makes the quote-acquisition costs transparent. The full probe panel separately incurred 151.524 in observed incremental commit transport, which was counted in probe paired utility. Diagnostics report transfer-only payback before instrumentation or local compute charges. Incremental transfer cost is zero where an existing usable panel already provides all timings. Against the no-history independent rule and charging the whole panel, point-estimate payback is 272,309 contracts, also with no finite worst-case payback.

`diagnostics.py` also integrates the true population laws on the held-out public prefixes to estimate the available generated-law expected benefit. This post hoc evaluation uses an evaluator-only population law and helps distinguish the economic decision ceiling from much larger proper-score improvements. It should be read separately from realized-trajectory results and with the solver's aggregate issue-time version stamping.

## Reproduction

Run with Python 3.11 and SciPy 1.10.1 from this directory. The checked-in freeze manifests lock the existing source and the archived ledger before production of split results. Outputs are uncompressed JSONL, JSON and CSV. The replay never calls a model or a service.

```powershell
$env:PYTHONWARNINGS='ignore:Unknown solver options'
python -B run.py witness --out reproduced
python -B run.py fit --out reproduced
python -B run.py test --out reproduced
python -B diagnostics.py --results reproduced
python -B replicate.py test --frozen-fit reproduced/frozen_fit.json --out reproduced_replication
```

Run the original stages with a new output directory for an independent reproduction. Provider-free benchmark systems may issue a solver-option warning for the requested single thread. `results/frozen_fit.json` provides the selected comparator and fitted probabilities. `results/comparisons.csv` lists all realized contrasts. `results/summary.json` includes confidence intervals, action flips, transport diagnostics, calibration, price sensitivity, and subgroup results. `results/test_pairs.jsonl` records each paired outcome and prediction. `replication_results/pairs.csv` gives the new clusters' paired endpoint contributions. The main outcome manifest lists files created before the separate post hoc diagnostics.
