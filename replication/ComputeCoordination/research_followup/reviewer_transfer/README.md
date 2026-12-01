# Held-out joint-forecast transfer

The frozen bank contains 56 independent synthetic templates with four paired conditions each. Eight templates, balanced between receiver and owner, were used for fresh direct-action requests to DeepSeek and Qwen. The analytic rule uses the difference between the two actions' conditional completion probabilities. It prices that difference at the net surplus from a commit and deducts the early message cost. It waits at a tie. The method requires a calibrated joint forecast over the presented variables, and its result is conditional on the stated protocol.

## Reproduce offline

From the repository root, using Python 3.11:

~~~sh
python -B research_followup/reviewer_transfer/collect_live.py --verify-only
python -B research_followup/reviewer_transfer/reproduce.py
~~~

The first command checks the frozen source and 64 request identities. The second checks the opening-gate amendment, compares the analytical decisions with the event executor and writes [results.json](results.json) and [margin_sensitivity.json](margin_sensitivity.json). The results contain the full bank and identical eight-template provider subset, with per-template achieved action labels, mechanism and joint-count reversal counts, matched deterministic comparators and terminal-status coverage. Accuracy and mean regret in the sensitivity report use the same assigned corners for all deterministic policies, and identical scorable corners for each available provider comparison. Percentile intervals group paired corners by template and preserve the engineered mechanism mix. The eight-template subset has only one template for six mechanisms, so its stratified intervals can be degenerate even when a fixed-regret difference is nonzero. The analyses at absolute margins 0.05, 0.10 and 0.20 are exploratory checks requested after review of the unfiltered findings.

## Design deviations

The frozen provider prompts and contract payloads were generated before model capture. The first offline scoring attempt stopped at its per-branch check because the archived executor could start work before opening if notice was already known. The [scoring amendment](SCORING_AMENDMENT.md) implements the contract's disclosed work-start rule by adapting the effective notice tick for the old executor. It was recorded before aggregate policy scoring. The freeze and the separate opening-gate amendment remain valid.

The amended comparison then confirmed physical and numerical agreement for the analyzed branches but stopped on the frozen generator's predicted number of positive corners. The generator priced its nominal threshold with eight times the per-column count rather than four times the count actually summed across the four columns. There were eight rows, but the two row counts in each column summed to a single column total. The resulting lower tariffs changed the realized thresholds. The final reproduction logs intended versus achieved conditions, keeps all 224 corners, and scores actions at the tariffs the providers actually received. It also records whether the fully informed single-rescue-cell baseline waits on all four corners of the split templates, a design prediction that failed. The source containing the original assertions remains frozen alongside this commentary and the final reproduction entrypoint.

The model calls use one observed answer per provider and corner. Model labels and request payloads are frozen, and no claim about provider repeatability or causal effects of alternative prompt formats follows from these responses.
