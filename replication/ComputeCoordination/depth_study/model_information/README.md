# DeepSeek with matched marginal and joint forecasts

This paired study tests whether a model uses public information on the dependence between immediate delivery time and the authorization window. The worlds for each template have the same visible marginals and different joint frequencies. There are 40 templates where the exact optimal action changes across worlds and 16 dominance controls. The sender and receiver each contribute 28 templates.

The four requests per template supply a marginal forecast, an independence-reference table, or the calibrated joint table for one of the two worlds. Each marginal or reference choice is evaluated in both worlds. All decisions are scored in the same scheduler against the same probability-weighted utility. The product reference matches the joint table format while supplying no evidence about dependence. The exact decision policies and a deterministic marginal-coupling guard use the simulator and supplied forecasts.

## Offline reproduction

Run from the repository root with Python 3.11 or later. Standard-library dependencies only.

```text
python -B depth_study/model_information/design.py
python -B depth_study/model_information/score.py
python -B depth_study/model_information/check.py
python -B depth_study/model_information/orientation.py
```

`design.py` verifies the manifest and reconstructs the 56 templates and 224 exact bodies. `score.py` verifies the cached API decisions and writes `results/summary.json` and `results/templates.jsonl`. `check.py` checks the contents of the requests, the matching constraints, the template balance, and the scored expected utilities with a separate formula. The archived responses in `raw/` include the provider model identity, usage, final reported action, and request hash. `protocol.md` records the pre-collection simulation, comparators, costs, analysis and routing rule.

The forecasts are calibrated by construction. The selected mix measures behavior on specific informational contrasts. Provider usage and response timing are tracked separately from simulated communication. Routing savings are hypothetical avoided provider calls measured using the observed token count and do not quantify hardware energy.

The post-capture orientation check compares each pair of joint-evidence decisions with the same decisions assigned to opposite worlds. Half this difference is the portion due to favorable orientation, compared with assigning the two decisions at random with equal probability. The remaining joint-versus-marginal difference comes from changes in how often the model acts across the pair. `orientation.py` writes both components and bootstrap intervals to `results/orientation.json`. A price-blind cue reaches every exact optimum on these constructed cases. The separate [packet-price follow-up](cost_transfer/README.md) changes tariffs within each new template and tests a setting where a single action per template has lower utility than tariff-aware decisions.

## Optional fresh capture

Set `DEEPSEEK_API_KEY` in the environment. This sends up to 224 billed requests plus bounded retries to DeepSeek. Use a fresh cache directory to preserve the archived records.

```text
python -B depth_study/model_information/capture.py --cache fresh-joint
python -B depth_study/model_information/score.py --cache fresh-joint --output fresh-joint-results
python -B depth_study/model_information/check.py --results fresh-joint-results
```
