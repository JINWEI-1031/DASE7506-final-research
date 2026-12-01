# Independent fixed-price audit

The 32 frozen prompts comprise eight constructed contracts with four conditions per contract. Each contract yields two matched reversal pairs and two matched negative-control pairs. The audit checked the candidate before freezing. The frozen cases and prompt files match those reviewed candidate files byte for byte. The freeze is dated 1 December 2026 at 13:28:28 UTC.

Run from the repository root with Python 3.10 or newer. The script uses the standard library and reads the frozen inputs and response archives offline.

```bash
python research_followup/fixed_price_audit/audit.py --out /path/to/audit.json
python research_followup/fixed_price_audit/audit.py --initial-only --out /path/to/audit_initial.json
```

Compare the generated JSON with [audit.json](audit.json) and [audit_initial.json](audit_initial.json). The second command uses the initial hosted batch and the local run. The corresponding primary results are in [results.json](../fixed_price/results/results.json).

## Design checks

For each of the eight joint states in a prompt, the audit computes the finish tick independently for waiting and sending early. Waiting starts work after the fallback quote, authorization opening, and notice arrival. Sending early uses the first of the immediate and fallback quotes. Both branches must finish by the deadline and horizon, and a commit requires gross value above exercise cost. The calculations charge the commit only if it occurs and charge the immediate packets whenever the model chooses to send them. Scheduled costs cancel in the difference. Exact rational arithmetic gives a minimum absolute utility gap of 0.220136 protocol units.

All four conditions within each contract retain the full arrival and authorization marginals, the same economic and timing fields, and the same largest individual rescue-cell probability. Fallback commit probability is also constant. At fixed low or high rescue probability, the negative control changes at least one frequency while preserving every rescue-cell frequency, both branches' commit probabilities, and the utility difference. Both layouts produce a wait-to-send oracle reversal from low to high rescue probability.

## Shortcut checks

| Inputs or rule | Correct on the bank | Leave-one-contract-out correct |
| --- | ---: | ---: |
| Packet and byte prices, all non-frequency fields jointly, either set of state marginals, largest rescue-cell probability, row order with state labels, or JSON key order | 16/32 for each | — |
| Frequency multiset with state labels and row positions removed | 16/32 | — |
| Best one-cell frequency threshold, sorting cells by arrival and authorization deadline first | 23/32 | 22/32 |
| Best threshold on the fast-arrival share within one authorization column, the column with the latest deadline | 24/32 | 23/32 |
| Best threshold on the sum of two fast-arrival columns, ranked second and fourth by deadline | 24/32 | 22/32 |
| One threshold on total probability of rescue, using the branch clocks and ignoring costs | 28/32 | 28/32 |
| Lookup using the entire frequency vector in its displayed order | 32/32 | — |

The lookup column gives the largest number of correct labels obtainable by assigning one answer to each distinct feature value in these 32 prompts. The full-vector lookup uses all 32 labels. For the threshold scans, each leave-one-contract-out fold fits the cutoff and direction on the other seven contracts. The rows reported as “best” were selected by inspecting this bank, so the held-out scores describe this fixed set and do not estimate performance on newly sampled contracts. Computing rescue probability from the branch clocks uses some of the intended reasoning. Its score shows how far a rule that skips the economic comparison can go. The tested feature classes leave other possible shortcuts open. Responses on these eight constructed contracts establish observed behavior on the panel.

## Smaller rescue cell analysis added after collection

Every prompt has exactly two positive-probability rescue cells. A rule that buys if the smaller of those cells has probability strictly above 0.10 gets all 32 oracle labels. The smaller-cell probability ranges from (1/44) to (1/10) in the low conditions and from (5/44) to (3/20) in the high conditions. This smaller-of-two rule applies to the two-cell structure. Extending it to three or more rescue cells requires choosing which order statistic to use.

Refitting a single threshold with each whole contract held out gets 30/32. The selected threshold is the midpoint between adjacent training probabilities that maximizes training accuracy. Ties use the lowest candidate threshold, then the first direction considered. Seven folds choose (47/440). The fold holding out J04 fits (83/880) and misclassifies both J04 low conditions at 0.10. The fixed 0.10 threshold and the selected smaller-cell feature came from inspecting the frozen bank. Their results describe the bank.

The rule agrees with 15 of DeepSeek's 32 actions and 17 of local Qwen's 32 actions. The post hoc rule and the oracle coincide throughout the frozen panel, so these agreement counts equal the corresponding correctness counts. For an offline counterexample, increasing J01's high-condition packet price from 1.20 to 1.50 preserves the smaller-cell probability (3/20) and moves the oracle to wait with incremental utility (-0.2074). Decreasing its low-condition price from 1.20 to 0.90 preserves (1/20) and moves the oracle to ask with incremental utility (+0.2990).

## Outcome scoring

The audit requires a completed response with one legal action in a one-field JSON object. It checks prompt hashes before scoring. It then counts fully correct contracts, correctly directed reversals, retained choices on negative controls, and mean loss relative to the oracle among scorable choices. A retained choice can be wrong on both conditions. A missing response leaves its comparison unscorable, and mean loss for all assigned conditions requires all 32 actions.

Each contract contributes four linked observations. The results report descriptive counts for this constructed bank. In particular, the denominators 32 and 16 count conditions and pairs that share contracts.

| Model and collection stage | Scorable | Correct | All-four-correct contracts | Correctly directed reversal pairs | Retained negative controls | Mean loss among scorable actions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DeepSeek Flash-1017 initial batch | 19/32 | 8/19 | 0/1 | 0/6 | 5/6 | 0.190454 |
| DeepSeek Flash-1017 continuation only | 13/32 | 7/13 | 0/1 | 0/3 | 2/3 | 0.190847 |
| DeepSeek Flash-1017 combined | 32/32 | 15/32 | 0/8 | 1/16 | 13/16 | 0.190613 |
| Qwen3.8-Flash | 0/32 | — | — | — | — | — |
| Local Qwen2.5-1.5B-Instruct, Q4_K_M | 32/32 | 17/32 | 0/8 | 1/16 | 13/16 | 0.166989 |

A local error replacing the hosted session metadata ended the initial batch after 19 DeepSeek responses. The continuation reused the same frozen DeepSeek provider request bodies for the last 13 prompts in the same order. Initial attempt and response files match the continuation lock's checksums. Every DeepSeek coordinate appears once across both batches. Stage-specific pair and contract denominators count observations available within that stage, so they exclude pairs that include one action from each batch. Qwen3.8-Flash made two transport attempts for a single prompt and collected zero responses before the protocol stop. The other 31 assigned prompts remained unsent.

## Local tariff intervention

Reproduce the independent checks for the separately frozen post hoc intervention.

```bash
python research_followup/fixed_price_audit/probe.py --out /path/to/probe.json
```

Compare against [probe.json](probe.json) and the [intervention results](../fixed_price_tariff_probe/results.json). The intervention reuses 16 archived layout-0 prompts and actions from the eight original contracts. Sixteen new prompts change only the packet price while keeping the forecast, all branch finish times, and both rescue-cell probabilities fixed. The low-rescue prices are 70% of the originals and the high-rescue prices are 130%, rounded to the nearest thousandth. The oracle flips for every pair. The smallest new absolute utility difference is 0.24. The fixed smaller-rescue-cell rule stays at the original answer for every pair, so it gets 16/16 at original prices and 0/16 at changed prices.

The price field is visible in every single prompt. A single threshold using only that field gets 13/16 new labels when fitted on all new conditions and 8/16 with one contract held out. Across the 32 old and new conditions together, those counts are 21/32 and 16/32. Exact prices distinguish all 16 changed-price labels by lookup fitted to these same items. In the pooled set, exact price lookup gets at most 24/32 because the two original-price labels within each contract disagree. These are descriptive shortcut checks on the post hoc intervention.

Local Qwen scores 9/16 at original prices and 8/16 at changed prices. It retains 15/16 paired choices. The only correctly directed price reversal is J06 high rescue, where the action changes from push to wait. The 15 retained choices comprise 12 immediate sends and three waits. All 16 pairs have two scorable actions, and no contract has both price pairs correct. Mean loss among the 16 actions is 0.152602 at original prices and 0.279063 at changed prices. The intervention reuses the original contracts and original layout-0 answers, so its results are reported separately.
