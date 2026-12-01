# Retrospective routing on the archived 144 DeepSeek requests

`replay.py` verifies the archived requests and replays both validated provider captures. It bypasses the simulated request when a public rule can choose an action, and uses the already captured action for undecided cases. The shortcut uses the current-cache flag and the gross-minus-exercise surplus. Support routing enumerates the same potential timing tuples and uses their lowest and highest incremental utilities without probabilities. Marginal routing tightens these bounds with a linear program constrained by the advertised equal marginal probabilities, allowing every possible dependence. All three guards resolve strictly positive or negative bounds and leave boundary ties undecided. The independent exact and always-wait rules are comparators. All outcomes remain on the archived synthetic protocol. Provider call and token counts are counterfactual bypass estimates, using each skipped request's actual recorded total token use.

Run from this directory on Python 3.11 with SciPy and the existing archived files. `pairs.csv` preserves the distinct results for the primary and repeat captures. `summary.json` includes paired contract-stratum bootstrap results, retaining archived sample sizes and resampling each pair together. The complete replay performs no provider calls. `benchmark.py` measures CPU wall time for the support guard and the cold and warm LP routing after the common outcome enumeration. Cold queries still share bitmap cache entries within each batch. The recorded timing is hardware-specific and excludes network and provider wall time. A hypothetical bypass can be estimated in provider tokens without equating tokens to compute, cost or energy.

```powershell
$env:PYTHONWARNINGS='ignore:Unknown solver options'
python -B replay.py
python -B benchmark.py
```
