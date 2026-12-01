# Packet-price transfer

The original matched-information cases admit a price-blind shortcut. This independent follow-up was frozen before its own requests to test whether the model responds to the packet tariff when timing, joint probabilities and rewards stay fixed. It uses 24 separately seeded templates, equally divided by seat. Within each seat, three templates switch from early to wait between 0.10 and 0.55 per packet, three switch between 0.55 and 1.40, three favor early at every price, and three favor waiting at every price. The absolute optimum margin must reach 0.08 utility units at every price. This deliberately enriched construction measures crossover behavior.

Each template supplies a single calibrated 2×2 table with four positive counts and equal marginals. There are three requests with identical bodies apart from the packet price in the user message. Within-template action order, option order and table row order stay fixed. Tariff request order rotates by replicate. There are no displayed labels for the crossover, exact action, seed, or simulated future. Use the same DeepSeek model, response schema and retry logic as the matched-information study. Scoring requires all 72 raw responses. The byte tariff remains 0.001. The changed tariff applies to each protocol packet including fallback, authorization and commit.

Score expected utility against the tariff-aware optimal policy, always wait, always early, a price-blind cue that acts if the fast-and-tight cell has count above four, and an evaluator-only price-blind ceiling that selects the best single action across the three tariffs for each template. The cue uses the favorable-pair count and does not vary its action across tariffs. Count correct actions, completely correct three-price sequences, changes across prices and changes from wait to acting as tariff rises. Compute paired mean utility differences at equal tariff weights, central 95% percentile intervals by 4,000 template resamples within seat/profile, seed 75062652, and expected regret relative to exact. The two studies use separate seeds and report separate results. Provider tokens are recorded independently of simulator costs.

From the project root, run the standard-library offline replay with the complete response cache:

```text
python -B depth_study/model_information/cost_transfer/tariff.py verify
python -B depth_study/model_information/cost_transfer/tariff.py score
```

The result files are `results/summary.json` and `results/templates.jsonl`. For optional fresh billed collection, set `DEEPSEEK_API_KEY` and run `python -B depth_study/model_information/cost_transfer/tariff.py capture --cache fresh-tariff`. Pass the same `--cache` and a separate `--output` to the scoring command.
