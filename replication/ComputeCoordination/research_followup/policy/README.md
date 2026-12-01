# What does a new timing audit buy?

The 16-probe policy learned the direction of simulated timing drift, but the gain did not cover the extra messages over 1,000 future contracts when compared with an equal mixture of the two historical site models. The primary comparison was specified in [PROTOCOL.md](PROTOCOL.md) before the fresh contracts were generated.

## Main comparisons

Each number is a modeled utility difference per future contract. The balanced experiment puts equal weight on five levels of reversal of the original site associations. Confidence intervals resample 80 independent deployment bundles, preserving the probe/test relationship and all counterfactual comparisons.

| Comparison | Expected change before new probe cost | Expected change after probe cost at 1,000 contracts (95% interval) | Simple payback at the point estimate |
| --- | ---: | ---: | ---: |
| 16 probes vs equal historical mixture | +0.00291 | −0.00774 [−0.00831, −0.00713] | 3,661 contracts |
| 4 probes vs equal historical mixture | +0.00145 | −0.00122 [−0.00172, −0.00068] | 1,836 contracts |
| 16 probes vs original validation-selected hazard policy | +0.01874 | +0.00809 [+0.00448, +0.01183] | 569 contracts |
| 16 probes vs independent timing forecast | +0.00629 | −0.00436 [−0.00589, −0.00264] | 1,693 contracts |

The single-trajectory scoring endpoint uses the same cases, policy decisions and probe charges. Its realized 16-probe minus equal-mixture result was −0.00867 [−0.01213, −0.00535]. The primary endpoint instead integrates over the specified future timing law for each public contract. Both evaluations are synthetic.

## Where does adaptation help?

| Probability of using the other site's timing association | Mean estimated reversal fraction after 16 probes | Gross expected gain vs equal mixture | Net at 1,000 contracts |
| --- | ---: | ---: | ---: |
| 0 | 0.061 | +0.00680 | −0.00384 |
| 0.25 | 0.295 | +0.00002 | −0.01063 |
| 0.50 | 0.499 | −0.00021 | −0.01085 |
| 0.75 | 0.710 | +0.00024 | −0.01041 |
| 1 | 0.947 | +0.00769 | −0.00295 |
| Independent timing at both sites | 0.491 | −0.00023 | −0.01087 |
| Reversal only at site 1 | 0.476 | +0.00036 | −0.01028 |

The unadapted historical site model also changes sign against the original hazard rule. Its expected advantage declines from +0.01870 at zero reversal to −0.00366 at 50% and −0.02602 at complete reversal. Fixed actions produce affine expected gains across this interpolation by construction. The new empirical quantities are the action consequences of paid estimation from coarsened rank observations and the comparison with a zero-new-probe mixture.

The learner integrates indistinguishable event ranks when updating its five candidate environments. At the extreme reversal levels it identifies the direction well enough to earn gross value. In the middle of the sweep the equal historical mixture already makes nearly the same decisions. The mean modeled charge of 16 probes is 10.644875 utility units per deployment. Dividing this by the mean gross gain gives the 3,661-contract simple payback. This calculation assumes an unchanged environment over the payback horizon, usable historical fits at both sites, availability of complete paired timing logs, and the stated tariff. It excludes infrastructure, computing, and the original historical training cost. It does not establish a universal price or payback time.

## Reproduction

From the project root, use the same Python 3.11, NumPy 1.26.4 and SciPy 1.10.1 environment as the original study:

```sh
python -W "ignore:Unknown solver options" -B research_followup/policy/run.py --out policy_audit_replay
python -B research_followup/policy/check_scores.py policy_audit_replay
```

The run generates 3,840 unique held-out prefixes and selects 1,280 unique full timing probes across the 80 deployments. Every method shares held-out prefixes. The five graded regimes and two falsification regimes reuse the same random draws. There were no external calls. [Cluster-level scores](results/cluster_scores.csv) support paired reanalysis, [all contrasts](results/contrasts.csv) give unrounded effects and intervals, and [summary.json](results/summary.json) pins the protocol and historical fit hashes. The independent score check uses only Python's standard library.
