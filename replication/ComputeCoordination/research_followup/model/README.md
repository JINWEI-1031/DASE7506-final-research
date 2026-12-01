# Which choices caused the models' price-transfer losses?

The 24 archived contracts offer three prices each for the same information and resources. On 17 contracts, DeepSeek chose early communication at more prices than the known optimum. On 16 contracts, Qwen did the same. Ordering the observed decisions so that early communication always goes to the cheapest price recovered 0% of DeepSeek's lost simulated utility and 5.7% of Qwen's. The frequent, economically important error in these templates was continuing to communicate in cases where waiting had the higher expected payoff.

## Archived decision ablation

Each template has two legal actions, waiting or communicating early. Let r be the probability that only early communication enables successful completion, V the gross task value after execution costs, m the extra number of early packets and b the number of early bytes. The advantage of early communication at packet price p is

    Δ(p) = r (V − p − 0.064) − m p − 0.001 b .

The commit triggered by a rescue costs one packet plus 64 bytes. A push uses one packet and 120 bytes, an inquiry and reply use two packets and 160 bytes. Because the slope is −(r + m), the best placement of any fixed number of early actions assigns them to the lowest prices. We preserve each model's count of early decisions, reorder them by price, and score the utility recovered. The remaining loss falls into excessive versus insufficient counts by comparing with the exact optimum. This gives an additive loss identity for every model and template. All components use expected simulated utility units per priced decision.

| Archived model | Mean loss [95% interval] | Recovered by ordering | Residual from too many early choices | Residual from too few | Exact sequences before → after sorting |
| --- | --- | --- | --- | --- | --- |
| DeepSeek | 0.3099 [0.2461, 0.3721] | 0 | 0.3099 | 0 | 7/24 → 7/24 |
| Qwen | 0.4365 [0.3385, 0.5296] | 0.0248 | 0.4099 | 0.0018 | 6/24 → 7/24 |

Among the 12 contracts designed to switch optimal actions across prices, DeepSeek chose early too often on 11 and Qwen on 10. Only one Qwen sequence and zero DeepSeek sequences put a preferred early action at a higher price while choosing wait at a lower one. A constant sequence is already monotone, so this finding permits models that ignore price altogether. The decomposition identifies properties of executed choices. The archive contains no controlled model-internal interventions or repeated draws per item.

## Factorial decision-rule ablation

The full deterministic rule uses the public joint timing table to compute r, reads the given price p and charges the seat's protocol costs. We then remove access to each input by using the product of marginals, treating both seats as if they send a single push, or assuming a fixed middle tariff of 0.55. All eight candidate policies execute their resulting actions in the same original joint worlds at the actual costs. Every cell uses the same 72 price-specific decisions.

| Timing forecast | Early packet and byte costs | Tariff used for decision | Correct actions / 72 | Correct entire sequences / 24 | Mean utility loss |
| --- | --- | --- | ---: | ---: | ---: |
| Joint | Per seat | Actual | 72 | 24 | 0.0000 |
| Joint | Per seat | Middle | 60 | 12 | 0.0886 |
| Joint | Push for both | Actual | 68 | 20 | 0.0238 |
| Joint | Push for both | Middle | 59 | 12 | 0.1092 |
| Product | Per seat | Actual | 58 | 10 | 0.0721 |
| Product | Per seat | Middle | 54 | 12 | 0.2365 |
| Product | Push for both | Actual | 53 | 8 | 0.1926 |
| Product | Push for both | Middle | 54 | 12 | 0.2365 |

At the actual tariff, removing both joint dependence and role-specific pricing costs an additional 0.0968 [0.0405, 0.1556] beyond the sum of their individual losses. Holding the middle tariff fixed alone costs 0.0886 [0.0517, 0.1217]. The full rule is the optimum by construction. The contrasts measure the consequences of incomplete input or incorrect pricing for that rule. Diagnosing what either model attends to would require presenting such alternative inputs to the same model and collecting fresh choices.

## Reproducibility and inference

Run the following from the project root with Python 3.11 or later. Only the standard library and the archived study files are used.

```sh
python -B research_followup/model/analyze.py
```

The script verifies 144 archived provider decisions through the existing independent audit. It cross-checks all 72 closed-form utility margins using a separate event-outcome enumeration, and verifies the additive loss identity by model and template. The unit of resampling is the complete three-price template, paired across models and rule variants. The intervals use 4,000 stratified resamples, keeping template counts by seat and optimal-action profile fixed. Each of the eight strata has three templates. The 24 templates were selected for specific crossover profiles. The intervals are conditional on that design, with no estimate of provider run-to-run variation.

[Analysis protocol](PROTOCOL.md) · [All template results](results/templates.csv) · [Estimates and intervals for both subgroups](results/summary.json) · [Source tariff design](../../depth_study/model_information/cost_transfer/README.md)
