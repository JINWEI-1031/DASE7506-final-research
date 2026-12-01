# Packet pricing, economic inputs and model regret

This is a retrospective secondary analysis of an existing, deliberately balanced tariff panel. Prior aggregate results and one illustrative item were visible when this plan was written. This plan fixes the new analyses before computing their aggregate results. It does not turn archived responses into independent confirmation.

## Question and sample

When two language models fail a three-price crossover, can a monotone response to price repair their losses? Separately, which available inputs does a simple expected-utility rule need to reproduce the simulator's optimal choices on these contracts? Use all 24 fixed templates, two seats, four optimal-action profiles and three prices (0.10, 0.55, 1.40). Use one archived response per model and price. Templates get equal weight; all three prices and both models always remain together within a template.

## Fixed-count repair and loss accounting

The two allowed actions are early and wait. Early adds one push or a two-packet inquiry and can add a successful commit. Its expected incremental utility is affine and strictly decreasing in packet price. The best action sequence with exactly k early actions therefore assigns them to the k lowest prices. This rule uses the observed count and listed prices only. It requires three choices for one template and cannot repair a single online query. The oracle's optimal count is used only for evaluation.

Take the raw mean regret per template. Split it into the utility recovered by sorting the model's decisions at fixed count and the regret remaining after sorting. Split the latter by too many versus too few early actions relative to the oracle. Report counts of reversed order, excessive/insufficient/correct counts, and full sequences correct before/after. Give the pooled decomposition, plus the crossover and constant-optimum groups separately. The fixed-count identity must hold case by case. Costs, actual actions and the simulator remain fixed. Avoid interpretations about the model's hidden reasoning.

## Factorial rule ablation

Reconstruct a rule with three binary factors, using only information present in a single prompt. (1) Use the given joint distribution, or multiply its marginals; (2) use per-role early-message packet and byte costs, or charge both roles the single-push costs; (3) use the actual price, or assume the middle tariff 0.55 for all three prices. Keep the per-success commit costs in all variants. Use each of the eight rules to predict early/wait, scoring each choice at the actual price, with true joint counts and actual accounting. Report correct choices, exact three-price sequences and regret. Report one-at-a-time losses from the full rule and the two-factor dependence × role-cost interaction with the true tariff. The rule supplied with the study's complete generating information is the oracle. The ablated rules are counterfactual decision rules, not interventions on the models' prompts. Check reconstructed margins against the separate archived scorer for all 72 prices.

## Uncertainty and scope

For mean component sizes and rule losses, use paired percentile intervals from 4,000 bootstrap samples (seed 75065523), resampling three templates with replacement within each original seat × profile stratum. Subgroups retain their original strata. Intervals describe template variation for the fixed enriched design. The analysis estimates neither provider sampling variance nor real deployment performance. No model calls, label tuning or inference about general model rankings.
