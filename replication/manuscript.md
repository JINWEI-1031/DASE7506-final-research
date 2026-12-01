# When Is an Early Quote Worth Buying? Testing Language-Model Decisions in Deadline-Constrained Compute Sharing

Liang Jinwei · DASE7506

## Abstract

A compute agent can wait for a routine quote or pay for an earlier one. We test whether language models adjust that purchase when its expected return changes. Our diagnostic combines action reversals, changes that should leave the action unchanged, and loss in contract utility. On eight notification contracts, neither DeepSeek-V4.1-Flash-1017 nor Qwen3.8-Flash chose correctly in all four conditions of any contract; a rule assuming independence lost less utility than either model. In eight new fixed-price contracts, DeepSeek Flash-1017 and local Qwen2.5-1.5B each made one correct reversal in 16 pairs. Yet a smaller-cell threshold solved all 32 conditions. Changing only the fee defeated that rule on all 16 repriced cases; local Qwen correctly switched once. These results concern the recorded direct-choice configurations and selected synthetic contracts. Separately, usable and equal-size inert advance quotes produced 47 and 34 timely acceptances in 48 trials each on one host under contention. Code and archived responses: <https://github.com/JINWEI-1031/DASE7506-final-research>.

## 1. The purchase decision

At tick zero, a requester must decide whether to pay for an extra quote. Its four-tick job can start only when it has both a usable quote and permission to work. A fast quote arriving at tick one can save a job whose permission closes at tick seven, provided notice arrives by tick three. If permission lasts to tick eighteen, the routine quote scheduled for tick eleven is already early enough. A scheduler knows that half the advance quotes are fast. It also knows how often each permission window occurs. The scheduled traffic is charged under both choices and cancels in the comparison. What matters to the buyer is which windows get the fast quotes.

Our question is whether a language model changes its action when these *pairings* make the purchase worthwhile, and keeps its action when a change in the reported frequencies has no bearing on the purchase. A wrong purchase spends a packet fee. A wrong decision to wait can forfeit a valuable submission. Counting correct answers alone gives these errors equal weight.

We contribute a decision diagnostic: pair contracts that require a reversal, pair changes that should preserve the action, and compare model choices with partial-information rules using their utility loss. We then change fees to challenge a rule that passes the fixed-price test. A separate host experiment tests whether usable quote content affects timely acceptance. The contribution is the diagnostic design and its observed failures, rather than a new information-value formula or scheduling algorithm.

## 2. Related work

Howard values information through its consequences for decisions [1]. Becker et al. show how the option to communicate later changes the value of communicating now [2]. Here a scheduled fallback makes the distinction measurable: an early quote that duplicates a timely submission adds no return. Horvitz and Barry distinguish the value of revealing time-critical information from the value a decision maker obtains from it [3]. We likewise measure the return available from a purchase and the loss on the action actually chosen.

Sparrow's scheduling probes can reserve a place at a worker before a task is bound to it [4]. Our offer and submission are likewise distinct events; a quote here never reserves capacity by itself. Dong et al. balance the expected benefit of asking a human a question against the cost of interrupting them [5]. In the present task the costs are packet and byte charges, and the future is specified in a finite table. MAMUBench places agents representing different users in competition for resources, including a compute budget [6]. We study one purchase in that kind of interaction. Chu and Shen distinguish whether a message conveys sufficient evidence from whether an agent selects and uses it effectively [7]. Here we can also attach a loss in expected contract utility to a missed switch.

We borrow two tests from behavioral evaluation. Contrast sets score related examples together, so a correct baseline answer cannot hide a missed reversal [8]. HANS deliberately makes a candidate heuristic disagree with the intended rule [9]. Analogously, a rule allowed to read only part of our forecast can expose what the task permits a solver to ignore [10]. For the new contracts we accompany required reversals with changes that should leave the action alone, drawing on the invariance tests in CheckList [11]. These comparisons test sensitivity to decision-relevant information; binary choices do not identify an internal algorithm.

## 3. Contract and timing

A requester can ask, an owner can push, and either can wait. Each decision is taken at the start of one episode in a specified role. Waiting preserves the scheduled query and quote. Early communication adds a second opportunity while preserving the routine path. A timely committed job returns gross value V, incurs an exercise cost, and sends a 64-byte submission packet. Write p for the charge per packet and b for the charge per byte. An early request and reply require two packets totaling 160 bytes. An unsolicited quote from the owner uses one packet totaling 120 bytes. Let C be this up-front charge, and let Q = V − exercise cost − p − 64b be the incremental net value of a successful submission.

Each world gives the arrival time of the advance, the interval during which the requester has authority, and the time at which notice of that interval arrives. Work can start only once a quote has arrived, the window has opened and the receiver has its notice. The start time plus the required w ticks must fall at or before both the window close and the horizon. The same condition applies to the fallback. For the tested static positive-surplus contracts, let r be the probability that the advance permits a timely submission and the fallback does not. An actionable quote identifies a usable offer. Authorization is a separate state of the requester and its notice can arrive later than the quote. Both actions receive the same benefit in worlds already served by the fallback. All the remaining difference in expected utility is Δ = rQ − C. The sign of Δ supplies the reference action. This calculation assumes that buying a quote does not displace another job. All gains and losses are in contract utility units, not currency.

**A contract that changes its answer.** Contract B01 assigns a value of 8 to a timely submission, an exercise cost of 1, a price of 0.4 per packet and 0.001 per byte. An early request costs C = 0.96 and an extra submission earns Q = 6.536. The forecast assigns integer frequencies totaling 20 across six possible futures. Two permission windows close at ticks 7 and 8. With notice at tick 3, a fast quote arriving at tick 1 allows four ticks of work and a commit at tick 7. The other tight window receives notice at tick 7, too late for the job. A third window closes at tick 18 and the routine quote at tick 11 is already sufficient.

![Timing of the tight and long authorization windows](figures/contract_timeline.png)

**Figure 1.** With notice at tick 3, the advance permits work from tick 3 to 7. This rescues the tight window. In the long window, the fallback also permits work from tick 11 to 15, so the advance adds no completion. Rows illustrate timing, not observed host milliseconds.

The four versions of B01 give equal weight to two joint tables for each notice assignment. Tables A and B swap how often a fast quote accompanies each tight window. The rates of fast quotes and of each authorization remain identical across A and B for a given assignment. The last two columns give the recorded answers to the same example.

| Tight window notified at tick 3 | Joint table | Added commit probability | Gain from asking | Best action | DeepSeek reply | Qwen3.8-Flash reply |
| --- | --- | ---: | ---: | --- | --- | --- |
| Closes at 7 | A | 7/20 | +1.3276 | Ask | Ask | Ask |
| Closes at 7 | B | 1/20 | −0.6332 | Wait | Wait | Ask |
| Closes at 8 | A | 1/20 | −0.6332 | Wait | Ask | Wait |
| Closes at 8 | B | 7/20 | +1.3276 | Ask | Ask | Ask |

Each model got three of the four choices right and missed a different reversal. The expected gains come entirely from the contract and packet charges. No realized job outcome was used to assign the correct action.

A marginal forecast alone gives a useful check. Given a 0.5 fast-quote rate and a 0.4 chance of a rescuable window, their joint probability can range from 0 to 0.4. In B01 it must exceed 0.96/6.536, or 14.7%, to pay for asking. The two assignments in the table cross this threshold.

## 4. Study design and observations

The authors wrote the contracts and assigned their row frequencies. Those frequencies are probabilities *inside a problem*. The observed quantities are the actions returned by the three models and the timing records from the host. Each dispatched hosted condition was a single-turn decision asking for the legal action with the highest expected net utility. A transport retry repeated the same request. Conditions left unsent by a stopping rule remain missing. A requester chose between asking and waiting; an owner chose between pushing and waiting. Every answer was scored under the joint distribution actually printed in that prompt.

| Decision study | Distinct contracts | Conditions per model | How conditions entered the study |
| --- | ---: | ---: | --- |
| Primary notice and tariff | 8 + 4 | 32 + 16 | Both hosted models saw every condition. |
| Initial transfer | 8 of 56 | 32 | Eight contracts covering seven mechanisms were selected before model collection. All 224 conditions were scored offline. |
| Targeted price check | 2 from the same 56 | 16 assigned | Two contracts were chosen after offline scoring. Qwen's first call timed out; 15 were unattempted. |
| Fixed-price follow-up | 8 new | 32 assigned | Both hosted services and one local checkpoint were assigned the same four conditions per contract. |
| Fee intervention, local only | Same 8 | 16 reused + 16 new | Sixteen original replies from one layout were paired with sixteen new replies after a fee change. |

We requested `deepseek-flash` on 1 December 2026. DeepSeek documented the alias as **DeepSeek-V4.1-Flash-1017**, abbreviated **DeepSeek Flash-1017** [12]; the responses themselves returned the alias. Qwen's official name and returned ID were **Qwen3.8-Flash** and `qwen3.8-flash` [13]. Hosted direct-choice runs used temperature zero, thinking disabled, a 96-token output limit and generic JSON. The local model was **Qwen2.5-1.5B-Instruct** [14], quantized as Q4_K_M and run with llama.cpp b12864. Its grammar controls restrict replies to the two legal actions [15]. The reported scores evaluate these configurations, without external reasoning tools.

A valid response had to stop normally and contain exactly one legal action field. The early prompt said the JSON should *contain* that field; both hosted services nevertheless met the stricter parser requirement on all 48 primary prompts. The fixed-price prompt explicitly required one field. Section 6 isolates this wording difference for the local checkpoint.

We score individual choices, complete four-choice patterns and loss in expected contract utility. A correct choice has zero loss; an error loses the absolute utility difference. A full pattern is one contract, even when several models or prompt variants reuse it. The fixed-price panel adds eight contracts; the fee intervention reuses them. The 16 reversal pairs in that panel are nested within eight contracts, rather than 16 independent contracts. We report descriptive scores for these selected banks, not a population ranking of models.

The initial transfer subset was selected before model collection. Targeted price and fixed-price follow-ups were designed after earlier offline diagnostics; the local fee intervention followed discovery of the smaller-cell rule. These are sequential diagnostic studies, not one prospectively specified confirmatory test. Missing service responses remain missing, rather than incorrect choices.

## 5. Decision results

### 5.1. Notification and tariff

The notice panel crosses two notice assignments with two joint tables in each contract. In each of the eight contracts buying is optimal twice and waiting twice. The preselected main endpoint was a correct action in all four conditions. The four tariff contracts cross two joint tables with two packet prices; buying is optimal once per contract. The two panels contain equal numbers of owner and requester contracts, and their cases are equally weighted within a panel.

**Hosted decisions.** Each service chose directly from the legal actions given in the prompt. The recorded output contains the choice; how the model arrived at it is unobserved.

| Panel | Model | Correct choices | All four correct | Mean loss |
| --- | --- | ---: | ---: | ---: |
| Notice | DeepSeek Flash-1017 | 17/32 | 0/8 | 0.419 |
| Notice | Qwen3.8-Flash | 15/32 | 0/8 | 0.396 |
| Tariff | DeepSeek Flash-1017 | 13/16 | 1/4 | 0.240 |
| Tariff | Qwen3.8-Flash | 11/16 | 0/4 | 0.241 |

**Programmed rules.** These comparisons require no model. Always early sends the role-appropriate request or offer. The product-of-marginals rule keeps prices and clocks but assumes that quote speed and authorization are independent. Full enumeration of the actual table provides the answer key.

| Panel | Programmed rule | Correct choices | All four correct | Mean loss |
| --- | --- | ---: | ---: | ---: |
| Notice | Always wait | 16/32 | 0/8 | 0.508 |
| Notice | Always early | 16/32 | 0/8 | 0.264 |
| Notice | Product of marginals | 16/32 | 0/8 | 0.243 |
| Tariff | Always wait | 12/16 | 0/4 | 0.359 |
| Tariff | Always early | 4/16 | 0/4 | 0.777 |
| Tariff | Product of marginals | 12/16 | 0/4 | 0.076 |

On the 16 notice pairs that required opposite choices, DeepSeek switched once, correctly. Qwen switched five times, twice in the correct direction. DeepSeek missed 13 of 16 worthwhile purchases. Qwen instead made 11 purchases on the 16 conditions where waiting was better. The fixed policies’ loss gap has a separate cause: the missed worthwhile purchases cost 0.50846 per condition on average, while unnecessary purchases cost 0.26376. The paired observations describe these eight contracts. An independent fair coin would miss all eight full patterns with probability about 0.60.

For a rule unable to distinguish a pair's joint tables, waiting twice forfeits the positive gains; buying twice incurs the negative ones. Summing the lesser of these two losses for each pair and dividing by the number of decisions gives a lower bound. Using the same randomized purchase probability on both orientations cannot improve the expectation. In a post-collection check the independence rule attained the bound on both finite panels: 0.24306 units on notice and 0.07558 on tariff. Full-table enumeration loses zero.

### 5.2. Reversals at a fixed price

A diagnostic of the initial transfer bank found that pricing only the largest rescuable cell solved all 32 conditions sent to the models (220/224 in the full offline bank). A targeted price check admitted a price-only solution. Appendix C reports both checks and the executor correction. We therefore held the fee and largest cell fixed while changing a second opportunity. In each of eight new contracts, four authorization states and two possible quote arrival times define eight mutually exclusive futures. Two cells permit a timely submission only if the agent buys the advance. One of them has the largest rescuable frequency in all four conditions. Its frequency stays fixed. Moving probability into or out of the other can change the sign of the purchase's net value. The authors chose the eight templates for this property; all four conditions at each template share the same work schedule, costs and displayed action order.

For example, requester contract J01 charges 1.2 per packet and 0.001 per byte. Asking costs 2.56; one additional successful submission nets 8.736. Of 20 frequency units, the largest rescuable cell always carries four. The second carries either one or three. Thus the gain from asking is (5/20) × 8.736 − 2.56 = −0.3760 in the first case and (7/20) × 8.736 − 2.56 = +0.4976 in the second. The quote-speed and authorization marginals stay the same. A separate change swaps frequencies between two states that cannot supply an *additional* completion. It changes the appearance of the forecast while leaving the gain unchanged. Crossing the two changes gives two required reversals and two comparisons in which the action should stay the same.

We balanced the two roles, varied the numerical profiles and row positions across contracts, and gave the models the table without labels for its four conditions. The direct prompt explicitly required the single action field. The primary measure was getting all four choices right in a contract. A **correct reversal** requires the right action on both sides of a low-to-high pair. A **stable pair** requires the same choice across the two neutral layouts, even if both choices are wrong. An always-waiting agent earns every stability point and no correct reversal. These paired counts reveal a difference that single-condition accuracy averages away.

The bank separates some shortcuts exactly. Price, both marginal distributions, the largest rescuable cell and even the unordered multiset of counts are identical across a template's four conditions. A deterministic rule given only those inputs must choose the same action four times and gets exactly two right. Independent random choices can score higher or lower in a realized run but have the same 16/32 expectation. The closest condition to indifference still had an absolute gain of 0.22014.

**A remaining single-cell solution.** Inspection after construction revealed a different rule that passed all 32 cases. Identify the two cells where the advance rescues a submission, take the *smaller* cell's probability, and buy if it exceeds 0.10. Across the low conditions that probability never exceeded 4/40, while across the high conditions it was at least 5/44. The rule never adds the two probabilities or prices the message. Fitting a threshold anew on seven templates and applying it to the eighth yielded 30/32 over the eight held-out folds. The rule and family of features were identified on this bank; refitting the cutoff does not make this an independent validation. This discovery prompted the separate fee intervention below.

**Recorded choices.** All three models were assigned eight templates and 32 conditions. The first outcome counts fully correct templates out of all eight assigned. Missing templates are also listed so absence of evidence is visible. A dash indicates there were no observable decisions or complete templates on which to compute the corresponding rate.

| Model | Fully correct / assigned templates | Incomplete templates | Correct / scorable actions | Mean loss |
| --- | ---: | ---: | ---: | ---: |
| DeepSeek Flash-1017 | 0/8 | 0 | 15/32 | 0.191 |
| Qwen3.8-Flash | No valid responses | 8 | — | — |
| Local Qwen2.5-1.5B | 0/8 | 0 | 17/32 | 0.167 |

Both fully observed models solved 0/8 complete templates. Hosted Qwen's first condition timed out twice before any HTTP response, triggering the frozen stop; the other 31 conditions were unattempted. Its accuracy and loss are undefined.

| Model | Both ends of reversal correct | Reversal in wrong direction | Early on both ends | Wait on both ends | Choice stable under neutral change |
| --- | ---: | ---: | ---: | ---: | ---: |
| DeepSeek Flash-1017 | 1/16 | 2/16 | 8/16 | 5/16 | 13/16 |
| Local Qwen2.5-1.5B | 1/16 | 0/16 | 14/16 | 1/16 | 13/16 |

DeepSeek's correct reversal occurred in J03 under layout 0; local Qwen's occurred in J06 under layout 0. The full action matrix is in Appendix C. DeepSeek's records comprise 19 initial responses and 13 resumed requests. The sole correct reversal spans these collection intervals; this continuation completes the original bank and is not an independent replication.

### 5.3. Repricing the same contracts

The 0.10 rule makes a falsifiable prediction: at identical clock rows and counts it will make the same purchase at any fee. After identifying it, we kept the original low- and high-rescue cases from layout 0 of each of the eight contracts. We froze sixteen additional prompts for local Qwen, multiplying the per-packet fee by 0.70 on each low-rescue case and 1.30 on each high-rescue case. Fees were rounded to three decimals; nothing else in the matched input changed. Every reference action reversed and the smallest new advantage was 0.24 in absolute value. The checkpoint, decoding settings and visible action order were unchanged. The original sixteen replies had already been collected; the new sixteen came in a later session. This follow-up was chosen in light of the first bank and involves the same eight contracts.

The smaller-cell rule went from 16/16 correct at the original prices to 0/16 at the new prices. The model saw each absolute fee, without the previous fee or a change label. A retrospective price lookup solved the 16 new cases, so they do not independently exclude every shortcut. Across the combined 32 cases, template and fee alone allow at most 24/32 deterministic correct choices; the middle price requires both actions. Additional price-only checks appear in Appendix C.

Local Qwen got 9/16 original choices and 8/16 repriced choices right. It correctly reversed just once, on owner J06 after a price increase. Twelve pairs retained early communication, three retained waiting, and none reversed the wrong way. Six of the eight low-rescue purchases were already early at the original price; a price cut could make that answer correct without the model changing its choice. Across the 32 jointly examined choices it solved 0/8 four-condition templates. Mean loss rose from 0.15260 on the original cases to 0.27906 under changed fees, whose error magnitudes also changed. These pairs describe the same eight contracts across two sessions. No new hosted calls were made for this check.

## 6. Interface controls

A response can be executable and still buy the wrong quote. On the original 48 conditions, the local checkpoint's generic JSON replies were all rejected by the exact one-field parser. Forty-five contained an interpretable legal action plus extra fields allowed by the wording, two used duplicate keys, and one reached the token cap. Requiring exactly one field or applying a legal-action grammar made all 48 replies executable, with limited decision accuracy.

| Local configuration on the original 48 cases | Strictly accepted | Correct among accepted | All four correct among the 12 assigned contracts |
| --- | ---: | ---: | ---: |
| Original wording, generic JSON | 0/48 | Undefined | 0 complete contracts to score |
| Explicit one-field wording, generic JSON | 48/48 | 20/48 | 0/12 |
| Original wording, legal-action grammar | 48/48 | 22/48 | 1/12 |

The wording-only comparison was frozen before the new responses. Among the 45 originally interpretable replies, explicit wording preserved 41 actions: one change corrected an error and three introduced errors. The grammar preserved all 45, while two of the three additional actions were correct. These controls separate format compliance from purchase quality. Appendix A gives permissive parsing, exact losses and the numerical-prompt controls.

## 7. Quote content on one machine

On one Windows host, a controller scheduled the advance frame for 5 ms, the authorization notice for 18 ms and the fallback quote for 45 ms. Actual send times varied with scheduling delay. The advance could contain a usable offer or an equally sized inert payload. Both arms sent 263 application-layer offer bytes under the same schedule. A third arm sent only the fallback (133 bytes). The target and owner sent PBKDF2 jobs to a shared first-in, first-out worker. Client, ledger, worker and competitor shared one pinned logical CPU. Each result had an expected digest. The target counted as on time if the ledger finished accepting its submission before 75 ms. For the owner the cutoff was the result's digest check before 83 ms.

Each of 48 consecutive blocks contained all six combinations of message and CPU condition in randomized order, giving 288 trials. The paired unit is a block. The numbers below are accepted target submissions, out of 48 per cell.

| CPU condition | Usable advance | Equal-size inert advance | Fallback only |
| --- | ---: | ---: | ---: |
| Competitor active | 47 | 34 | 29 |
| Competitor idle | 48 | 39 | 43 |

The prespecified comparison under contention pairs the usable and inert frames within each block. Thirteen blocks favored the usable quote and none favored the inert one, a gain of 27.1 percentage points (conservative 95% interval 5.2 to 43.9). Stopping the clock at the end of worker computation instead would give 47 versus 38. The difference between 38 computations and 34 accepted submissions in the inert arm is why the endpoint matters. The interval uses simultaneous exact bounds on the two discordant-cell probabilities and assumes independent, exchangeable blocks. Consecutive execution permits drift or carryover. The estimated interaction with contention was +8.3 points (paired bootstrap interval −8.3 to +25.0); this does not establish a larger content effect under contention.

The owner's digest check finished on time in 44/48 usable and 38/48 inert trials under contention. Its paired change of +12.5 points has a conservative interval of −12.4 to +35.1. The controller selected every message. These measurements estimate the effect of quote content under this release schedule. They give no deployment estimate for a model choosing when to send it.

## 8. Scope and reproducibility

The recorded direct-choice configurations did not reliably adjust purchases to decision-relevant changes in these contracts. The small banks support that diagnosis, rather than a ranking of model families or a conclusion about what the models could do with more reasoning, a larger budget or tools. Thinking was disabled in the hosted runs. Repeated conditions and decoder variants do not increase the number of independent contracts.

The fixed-price bank still admits a smaller-cell shortcut, and the fee intervention reuses its eight contracts after that rule was discovered. A fresh evaluation should freeze the generator, feature diagnostics and primary endpoint before collecting independent contract families. Randomized prompt wording and action order, repeated captures and stronger reasoning configurations would test whether the present failures persist. The local fee change also coincides with a later collection session, so time and intervention effects are not separately identified.

The host experiment estimates quote-content effects under one release schedule on one machine, with controller-selected messages. It does not evaluate a deployed model policy. Estimating deployment value also requires real contract frequencies and the cost of acquiring joint telemetry.

From the extracted replication root, `python -B reproduce_paper.py` re-scores archived prompts, replies and event frames offline, without credentials. `python -B reproduce_paper.py --suite full` adds historical timing and numerical checks with pinned dependencies. SHA-256 manifests and request bindings check archive consistency; they are not independent authentication of a provider's backend execution. Local weights have a recorded hash; hosted aliases describe services at capture time. New inference and host runs require the specified runtime or services and can yield different results. Appendix B maps results to their inputs.

The main finding is a failure of behavioral adjustment in the tested configurations. The diagnostic also shows why high accuracy alone is insufficient: a rule can solve a selected bank while ignoring part of the purchase calculation. Whether the same failures persist on independent contracts remains open.

## References

1. R. A. Howard. Information Value Theory. IEEE Transactions on Systems Science and Cybernetics, 2(1), 22–26, 1966. https://doi.org/10.1109/TSSC.1966.300074

2. R. Becker, A. Carlin, V. Lesser and S. Zilberstein. Analyzing Myopic Approaches for Multi-Agent Communication. Computational Intelligence, 25(1), 31–50, 2009. https://doi.org/10.1111/j.1467-8640.2008.01329.x

3. E. Horvitz and M. Barry. Display of Information for Time-Critical Decision Making. UAI, 296–305, 1995. https://www.erichorvitz.com/vista.htm

4. K. Ousterhout, P. Wendell, M. Zaharia and I. Stoica. Sparrow: Distributed, Low Latency Scheduling. SOSP, 2013. https://doi.org/10.1145/2517349.2522716

5. Y. R. Dong et al. Value of Information: A Framework for Human–Agent Communication. ACL, 2026. https://doi.org/10.18653/v1/2026.acl-long.1987

6. S. Paliskara, N. Namchittai and A. Lampinen. Worse Together: How Performance Breaks Down in Multi-User Multi-Agent Teams. arXiv preprint, 2026. https://arxiv.org/abs/2610.00583

7. Y.-Y. Chu and X. Shen. What Must LLM Agents Communicate? From Information Loss to Communication Failures. arXiv preprint, 2026. https://arxiv.org/abs/2611.33318

8. M. Gardner et al. Evaluating Models' Local Decision Boundaries via Contrast Sets. Findings of EMNLP, 2020. https://doi.org/10.18653/v1/2020.findings-emnlp.117

9. R. T. McCoy, E. Pavlick and T. Linzen. Right for the Wrong Reasons: Diagnosing Syntactic Heuristics in Natural Language Inference. ACL, 2019. https://doi.org/10.18653/v1/P19-1334

10. A. Poliak et al. Hypothesis Only Baselines in Natural Language Inference. Seventh Joint Conference on Lexical and Computational Semantics, 2018. https://doi.org/10.18653/v1/S18-2023

11. M. T. Ribeiro, T. Wu, C. Guestrin and S. Singh. Beyond Accuracy: Behavioral Testing of NLP Models with CheckList. ACL, 2020. https://doi.org/10.18653/v1/2020.acl-main.442

12. DeepSeek. DeepSeek-V4.1-Flash-1017 Update. DeepSeek API Change Log, 17 October 2026. Accessed 1 December 2026. https://api-docs.deepseek.com/updates/

13. Qwen AI Platform. Qwen3.8-Flash, Model and API Reference. Accessed 1 December 2026. https://www.qianwenai.com/models/qwen3.8-flash#api-reference

14. Qwen et al. Qwen2.5 Technical Report. arXiv preprint, 2024, revised 2025. https://arxiv.org/abs/2412.15115

15. S. Geng, M. Josifoski, M. Peyrard and R. West. Grammar-Constrained Decoding for Structured NLP Tasks without Finetuning. EMNLP, 2023. https://doi.org/10.18653/v1/2023.emnlp-main.674

## Appendix A. Supporting analyses

### A.1. Parsing and wording details

The permissive reader recovered 20 correct choices among the 45 interpretable generic-JSON replies. Using those choices and waiting on the remaining three would give 22/48 correct and mean loss 0.45854. This describes a caller with a fallback, rather than the strict parser.

On the same 45 interpretable prompts, explicit one-field wording changed mean loss from 0.47198 to 0.48100. Under the legal-action grammar all 45 actions were preserved; two of the three additional actions were correct. These are paired comparisons on the original contracts, not new independent samples.

Reversing only the order of the two allowed values in the response grammar changed 0/48 actions. The action order displayed in the prompt remained fixed. This rules out a dependence on the hidden enumeration order for these recorded choices. Both direct runs used four CPU threads and applied the same grammar apart from that ordering.

Does supplying the answer's ingredients help? In one version each prompt ended with the true rescue probability r, incremental submission value Q and up-front cost C. Each value was defined. The prompt omitted the recommended action and the multiply-and-compare formula. In the control we appended the row count, total frequency and number of legal actions at the same position under the same three labels. These quantities were truthful and constant at 6, 20 and 2. The two appended passages had different wording and could have different token lengths. The assisted and control runs both used three CPU threads, the same local weights, constrained decoding and the same 48 cases.

**Observed local model replies.** Each row below uses the same Qwen2.5-1.5B weights and a legal-action grammar. “Accepted” counts replies the caller could execute under its one-field requirement. All four rows use the same 48 contract conditions.

| Prompt or grammar change | Accepted replies | Correct decisions | Contracts with all four correct | Mean loss per decision |
| --- | ---: | ---: | ---: | ---: |
| Direct prompt | 48/48 | 22/48 | 1/12 | 0.45036 |
| Only grammar enumeration reversed | 48/48 | 22/48 | 1/12 | 0.45036 |
| Format counts supplied | 48/48 | 20/48 | 0/12 | 0.43501 |
| Rescue probability, value and cost supplied | 48/48 | 23/48 | 0/12 | 0.40339 |

The format-count control bought the advance on all 48 cases. Supplying the economic quantities changed three of those purchases to correct waits and left the other 45 actions unchanged. Relative to the direct grammar run the numerical card corrected three choices and spoiled two. It did not produce a fully correct four-condition contract. A separate Python comparison applying rQ > C to the printed values gets 48/48, all 12 contracts, and zero loss. It consumes external quantities calculated from the true table and generates no model response. Its score establishes that the card contains sufficient information. The three corrected choices under the model do not establish that it performed that calculation.

**Which contracts require joint timing data?** Write F for a fast quote and W for a rescuable window. In B01 and its static-panel counterparts, meeting both conditions is necessary and sufficient for an extra completion. If only their respective probabilities 0.5 and 0.4 are available, their overlap can lie anywhere from zero to 0.4. Even the best dependence cannot justify the purchase when 0.4Q < C. This certifies waiting in all eight high-price conditions in the tariff panel. The admissible interval crosses break-even in all 32 notice and eight lower-price conditions. For B01, break-even occurs when the overlap exceeds 0.96/6.536, or 14.7%. These bounds certify when the marginals alone determine which action is optimal, and when admissible tables can disagree. The return on acquiring new telemetry would also depend on the probability of encountering the different tables and on the cost of observing them.

**Historical tasks.** In an adaptation of MAMUBench, quantized Qwen2.5-1.5B-Instruct generated 32 priority classifications. Two prompt formulations gave 16 matched comparisons and changed one classification. Applying those decisions in three seeded worlds produced 24 native episodes. Each pair of episodes under the two prompts had the same native utility. The three seeds replayed the decisions and therefore cannot count as three independent judgments by the model.

A second experiment isolated extraction of a structured quote. On 30 held-out prompts, local Qwen2.5 models at 0.5B, 1.5B and 7B correctly extracted all fields on 4, 18 and 5 prompts respectively. The nonmonotone scores come from a particular decoding and parsing pipeline. In particular, the 18/30 tells us about the 1.5B model's interface with a parser. The same checkpoint's 22/48 on the constrained decision task evaluates a different operation. Each score uses the original prompts and reference labels for its own task.

The original priority records and episode outcomes are in `round3/external/model_results/` in the replication workspace. The size comparisons use `three_projects/resource_scale/` and `three_projects/resource_seven/`. They document the earlier measurements and their distinct tasks. Only unique prompts count toward inference sample sizes. The companion `ComputeCoordination/paper/Appendix_Decision_Bounds.md` gives the derivations and admissible policy class for the main information bounds.

## Appendix B. Tracing a result to its input

The paths in this table begin at `ComputeCoordination/` in the replication package. The packaged data support offline rescoring. Fresh acquisitions can yield different replies or timings.

| Result | Raw or frozen input | Offline command from `ComputeCoordination/` |
| --- | --- | --- |
| Main hosted choices | `research_followup/blinded_models/requests.jsonl` and `records.jsonl` in that directory | `python -B research_followup/blinded_models/audit_fresh.py` |
| Marginal-only regret bound and baselines | `research_followup/blinded_models/cases.jsonl`; derivation in `paper/Appendix_Decision_Bounds.md` | `python -B research_followup/paper_data_audit/analyze.py` |
| Transfer and targeted provider decisions | `research_followup/reviewer_transfer/provider_records.jsonl` and `targeted/provider_records.jsonl` under the same directory | `python -B research_followup/reviewer_transfer/reproduce.py` and `python -B research_followup/reviewer_transfer/targeted/study.py --score` |
| Local decoder and two prompt cards | `research_followup/local_qwen_paper/raw_main_*.jsonl` and `research_followup/decision_support/schema_results/raw_*.jsonl` | `python -B research_followup/local_qwen_paper/score.py` and `python -B research_followup/decision_support/score.py --schema` |
| Notice-pair switches, earliest-notice shortcuts, independent tick sweep and worker-end sensitivity | Frozen primary, stress and transfer cases plus native timing frames | `python -B research_followup/paper_data_audit/verify_review_evidence.py` |
| Wording-only local control | `research_followup/prompt_clarity/` (freeze, raw replies and paired scoring) | `python -B research_followup/prompt_clarity/study.py score` |
| Windows deadline acceptance | `research_followup/native/recorded/frames.jsonl.gz` | `python -B research_followup/paper_data_audit/verify_native.py` |
| Fixed-price panel and local replies | `research_followup/fixed_price/` (initial and continuation ledgers), plus `fixed_price_local/` and `fixed_price_audit/` under `research_followup/` | `python -B research_followup/fixed_price/report.py --help` and the study READMEs give the scoring and audit commands. |
| Additional local fee intervention | `research_followup/fixed_price_tariff_probe/` (paired original and changed-fee requests and raw local output) | `python -B research_followup/fixed_price_tariff_probe/study.py verify` |

## Appendix C. Transfer diagnostics and collection detail

### C.1. Transfer banks and price-only controls

A shortcut can pass the primary bank. Selecting the earliest *positive* authorization notice and pricing its fast-quote frequency gets 32/32 notice and 16/16 tariff choices right. It never asks whether the scheduled quote would have been sufficient. In a separate frozen stress set the rule falls to 8/16 against 16/16 for full enumeration. Only programmed rules were evaluated on those 16 conditions.

A larger transfer bank varied permission opening, horizon, scheduled arrival, job duration, quote revision, price, or distribution of rescue probability between two cells. A check before aggregate scoring found the executor could start work before a window opened; the amended gate agreed with a separate tick-by-tick replay of 3,584 action paths. The generator also used twice the actual total frequency to set its prices. We retained the prices shown to respondents. Only 43/56 contracts produced the planned number of early-optimal actions.

On the eight contracts selected for the initial hosted run, DeepSeek chose correctly on 15/32 conditions and Qwen on 11/32; both returned all 32 answers and neither got all four conditions of any template right. A program that knew which cells could rescue the job but priced only the largest such cell answered **32/32**. In the entire 224-condition bank it scored **220/224**. Thus a perfect score on the subset actually shown to the models could not distinguish single-cell pricing from evaluating the joint table.

We selected the only two templates that exposed errors by that rule, H55 and H56, and added a higher-price control to each original condition. A second shortcut emerged: every original-price condition required buying, every raised-price condition required waiting. Price alone answered 16/16. DeepSeek scored 9/16. It bought once on the four original cases where both rules agreed on buying and once on the four where only full evaluation favored buying. Three waits on the latter cannot therefore diagnose use of the largest-cell rule. The fixed-price follow-up in Section 5.2 holds the fee and largest cell fixed.

### C.2. Fixed-price actions and interrupted collection

**Where the two correct reversals occurred.** Each cell shows the actions under neutral layouts 0 and 1, in that order. W denotes wait; E denotes the role's early action (ask or push). The reference pattern in every row is W W at low rescue probability and E E at high rescue probability.

| Contract | DeepSeek, low | DeepSeek, high | Local Qwen, low | Local Qwen, high |
| --- | --- | --- | --- | --- |
| J01 | E E | W E | E E | E E |
| J02 | E E | E E | W E | W E |
| J03 | W E | E E | E E | E E |
| J04 | W W | W W | E E | E E |
| J05 | E E | E E | E E | E E |
| J06 | E E | E E | W E | E E |
| J07 | W W | W W | E E | E E |
| J08 | W E | W W | E E | E E |

DeepSeek's correctly oriented switch occurred in J03 under layout 0; local Qwen's was in J06 under layout 0. Both models bought in every version of J05, obtaining two single-condition answers right without changing a decision. In J04 and J07 the two models took opposite constant actions, again earning two correct answers apiece. The services' similar total scores conceal different purchases on the same contracts.

DeepSeek's 32 responses span two collection intervals on 1 December. A Windows error writing session metadata interrupted collection after 19 archived responses. A separate administrative protocol restricted the continuation to the final 13 stored requests in their original order. Each of the 32 response IDs was unique, and all responses returned `deepseek-flash` with the same opaque service fingerprint. The initial block gave 8/19 correct (mean loss 0.19045), the continuation 7/13 (0.19085). The one correct reversal spans the two blocks. This is a recovery of missing requests, not an independent replication. Appendix B identifies both ledgers.

### C.3. Retrospective checks on the fee intervention

On the sixteen repriced cases a lookup table fitted to the displayed prices got 16/16. The best single price cutoff got 13/16 in sample and 8/16 when fitted on seven contracts and tested on the eighth. These checks were chosen retrospectively and limit what the new items alone establish. They do not identify the algorithm used by the model.
