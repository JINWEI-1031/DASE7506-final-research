# Model evidence and a paired utility check

The blinded panel shows why exact action accuracy and utility should both be reported. A deterministic rule that replaces the joint timing forecast with the product of its marginals loses less utility than either provider in both panels. Its accuracy is lower than DeepSeek's, and it gets no full contract right. Each comparison is paired within the same synthetic contracts.

## Blinded panel

The rule retains the public authorization notices, the actual tariff, and seat-specific packet and byte costs. It constructs the product of the marginal distributions of arrival time and the complete authorization tuple. It sends early when the additional probability of a successful commitment, multiplied by the net benefit of commitment after its packet and byte charge, exceeds the extra early communication cost. It chooses wait at a tie. The outcome scorer uses the original joint timing table. The rule's actions are invariant across joint table orientations at each fixed notice assignment or tariff.

| Panel and strategy | Correct corners | All corners correct | Early when wait optimal | Wait when early optimal | Mean utility loss |
| --- | ---: | ---: | ---: | ---: | ---: |
| Notice, always wait | 16/32 | 0/8 | 0/16 | 16/16 | 0.50846 |
| Notice, always early | 16/32 | 0/8 | 16/16 | 0/16 | 0.26376 |
| Notice, product of marginals | 16/32 | 0/8 | 12/16 | 4/16 | 0.24306 |
| Notice, DeepSeek Flash | 17/32 | 0/8 | 2/16 | 13/16 | 0.41858 |
| Notice, Qwen3.8 Flash | 15/32 | 0/8 | 11/16 | 6/16 | 0.39625 |
| Tariff, always wait | 12/16 | 0/4 | 0/12 | 4/4 | 0.35918 |
| Tariff, always early | 4/16 | 0/4 | 12/12 | 0/4 | 0.77750 |
| Tariff, product of marginals | 12/16 | 0/4 | 4/12 | 0/4 | 0.07558 |
| Tariff, DeepSeek Flash | 13/16 | 1/4 | 0/12 | 3/4 | 0.23964 |
| Tariff, Qwen3.8 Flash | 11/16 | 0/4 | 4/12 | 1/4 | 0.24080 |

Each loss is the average expected utility forgone relative to the public joint-table optimum. Under notice changes, missed beneficial communication contributed 0.38291 of DeepSeek's 0.41858 average loss and 0.21563 of Qwen's 0.39625. Under tariff changes, all of DeepSeek's loss came from missed beneficial communication. Qwen's tariff loss was split between unnecessary communication (0.14314) and missed beneficial communication (0.09766).

In the notice panel, the signed interaction is the early-send rate on corners where early is optimal minus the rate where waiting is optimal. It is +0.0625 for DeepSeek (3/16 − 2/16) and −0.0625 for Qwen (10/16 − 11/16). The joint-table optimum scores +1 and the product-of-marginals rule scores zero.

The sharp loss floor for a rule that cannot distinguish orientations uses each fixed template and notice assignment or tariff as one pair. If the rule waits in both corners, add the positive early-send advantages. If it sends early in both, add the magnitudes of the negative advantages. The smaller of these two sums is a lower bound that a deterministic pair-constant choice attains. Mixtures of the two choices have at least that expected loss. Summing pair minima and dividing by the number of corners gives 0.2430625 for notice and 0.075575 for tariff. The product-of-marginals rule attains both floors on this bank. A deterministic rule restricted in this way cannot get all four corners right because each template contains at least one orientation pair with different optimal actions.

| Paired net utility difference per corner | Notice | Tariff |
| --- | ---: | ---: |
| Qwen minus DeepSeek | +0.02233 | −0.00117 |
| DeepSeek minus product of marginals | −0.17551 | −0.16406 |
| Qwen minus product of marginals | −0.15319 | −0.16523 |

The estimated advantage of the marginals rule over either provider persists under every single-template deletion in each panel. The Qwen minus DeepSeek contrast changes sign under single-template deletion in both panels. The seed-fixed, seat-stratified 95% bootstrap ranges for this provider contrast are [−0.07713, +0.12976] in the notice panel and [−0.03893, +0.03660] in the tariff panel. These are descriptive sensitivity measures from 8 and 4 synthetic templates. Each has four repeated corners and one scorable response per provider per corner. Seat comparisons use only four notice templates and two tariff templates per seat. Template resampling gives no estimate of response variability under repeated provider calls.

### Full-template reference rates

Four independent fair choices get all four right with probability 1/16. The deterministic always-wait and always-early policies get zero complete contracts on both panels by construction. The reference calculations below assume independent template outcomes. The final column inverts the probability of zero successes to show a one-sided 95% upper bound under hypothetical independent and identically distributed template sampling. The frozen synthetic panels support descriptive counts, while this sampling calculation illustrates their limited resolution.

| Templates | Expected complete contracts under fair guessing | Chance of zero complete contracts under fair guessing | Illustrative upper bound after zero |
| ---: | ---: | ---: | ---: |
| 4 | 0.25 | 0.7725 | 0.5271 |
| 8 | 0.50 | 0.5967 | 0.3123 |
| 16 | 1.00 | 0.3561 | 0.1707 |
| 32 | 2.00 | 0.1268 | 0.0894 |
| 48 | 3.00 | 0.0451 | 0.0605 |
| 64 | 4.00 | 0.0161 | 0.0457 |

In B01, the early quote arrives at tick 1 or 10. The fallback query is sent at tick 1 and its quote arrives at tick 11. Assigning notice arrival at tick 3 to either the short or long authorization window lets a receiver with the fast quote start work at tick 3 and finish at tick 7. This meets both the short tick-7 deadline and the long tick-8 deadline. The other window receives its notice at tick 7 and yields no such rescue. The wide window [open 0, deadline 18, notice 0] already permits commitment when using the fallback quote. Every forecast has total frequency 20. The difference between early-send and wait expected utility is the stored integer margin divided by 20,000.

## Evidence lineage

| Source | Decision or replay count | Unit and scope |
| --- | --- | --- |
| [Initial DeepSeek and its repeat](../../deepseek_experiment/README.md) | 144 initial and 144 repeat decisions | The same 144 independently seeded contracts in 24 strata. Exact inter-capture agreement is 121/144. This is the only provider repeatability result for this panel. |
| [Archived matched-marginal study](../../depth_study/model_information/README.md) and [same-label audit](../blinded_models/archive_results.json) | 224 decisions per provider across four prompt arms | 56 templates shared by the two providers. 40 switch templates and 16 dominance controls. The same-label diagnostic uses the two joint arms only, with 3/40 correct switch pairs per provider. The archive's count-based cue is correct on all 56 joint pairs. |
| [Archived tariff study](../../depth_study/model_information/cost_transfer/README.md) and [loss decomposition](../model/README.md) | 72 decisions per provider across three prices | 24 shared templates. 17/24 DeepSeek and 16/24 Qwen templates have excess communication. Eight deterministic rule ablations also reuse these exact 72 corners. |
| [Qwen thinking pilot](../../depth_study/model_information/qwen/thinking_pilot/protocol.md) and [result](../../depth_study/model_information/qwen/thinking_pilot/independent_results/summary.json) | 56 prompts, 112 calls | 16 information and eight tariff templates drawn from the same old panels. At a 2,048-token budget, thinking-on produces 56 length stops with no scorable choice. Thinking-off produces 54 valid choices. The identified legal-action utility bounds span both signs. |
| [Blinded notice and tariff panel](../blinded_models/README.md) | 97 attempts and 96 scorable provider responses | 12 new shared templates with four corners each. A single HTTP 503 incurred the extra request. [The shortcut stress bank](../blinded_models/stress/stress_protocol.md) is a separate four-template, 16-corner simulation without model responses. |
| [Original Qwen2.5-1.5B witness](../../qwen_witness/README.md) | One archived trace | The handoff timing interventions replay the same underlying task. |
| [MAMUBench scripted comparison](../../supplements/mamubench/README.md) | 175 episodes | Seven official scenario specifications × five seed epochs × five scripts. Fixed and selective messaging pair on 35 blocks. Official welfare, completed jobs and spent and wasted tokens are equal in all pairs, while messages drop from 640 to 180. The upstream engine and scoring are pinned. The allocator and messaging rules are scripted. |
| [MAMUBench exploratory records](../../supplements/mamubench/recorded/) | Local Qwen2.5-1.5B produces 32 priority labels, and Sol independently supplies eight labels | Two scenarios. Qwen's 16 paired visible inputs appear under two prompts and one label changes. Replay gives 24 Qwen and six Sol episodes by reusing these labels across seeds. Paired Qwen prompt variants have equal native utility. Sol covers only the direct coordinator prompt. |

The sibling course experiments have other local Qwen evidence. The structured quote extraction task shares 30 unique holdout prompts across the 0.5B, 1.5B and 7B Qwen2.5 checkpoints, with 4, 18 and 5 exactly correct full quotes. Those fixed quotes are reused on 96 synthetic coordination contracts, so prompt-level accuracy uses the 30 prompts. The separate authorization task has 60 text-case pairs per local model, measured under a different protocol. Neither task measures this blinded tick-zero decision. See the workspace paths three_projects/resource_scale/README.md, three_projects/resource_seven/README.md and round3/intent/REPORT.md.

## Reproduce

From the ComputeCoordination root with Python 3.11 or later, run the following offline command. It verifies the design freeze and request records, then scores the paired outcomes and writes the source hashes and template-level results to [results.json](results.json).

```sh
python -B research_followup/paper_data_audit/analyze.py
```
