# Explicit response contract on the local model

Explicit one-key wording raised strict format compliance from 0/48 to 48/48 under the same generic JSON-object decoding. The model chose the utility-maximizing action in 20/48 cases and missed at least one decision in every contract. Both captures contain 48 model responses with zero missing requests and zero request errors.

## Wording change

The archived system prompt said “Return exactly one JSON object containing the key action, with one legal action as its value.” The follow-up replaced that sentence with “Return exactly one JSON object with exactly one key named action. Its value must be one legal action. Do not include any other fields.” The archived wording specified the required key and allowed the additional fields that the strict parser rejects. The Qwen2.5-1.5B-Instruct Q4_K_M checkpoint, llama.cpp build, original request order, remaining text and decoding settings were held fixed. Generation used four CPU threads, seed 7506, temperature zero and a 96-token limit. The [protocol](protocol.md) and [freeze](freeze.json) predate the new responses. The reference outcomes were already known at design time.

## Format and choice outcomes

| Wording and parser | Eligible out of 48 | Optimal among eligible | Fully correct out of 12 contracts | Mean regret among eligible |
|---|---:|---:|---:|---:|
| Archived, strict | 0 | Undefined | 0 | Undefined |
| Archived, relaxed | 45 | 20/45 | 1 | 0.47198 |
| Explicit, strict or relaxed | 48 | 20/48 | 0 | 0.45881 |

The original responses had 45 normally stopped objects with an unambiguous legal action and additional fields, two with duplicate action keys and one token-limit stop. The relaxed parser recovered a legal action from the 45 objects with additional fields. Nine original contracts had all four actions eligible under that parser. The explicit prompt produced a normally stopped one-key object in all 48 cases. Its utility-maximizing choices were 16/32 on notice cases and 4/16 on tariff cases. The corresponding mean regrets were 0.29947 and 0.77750 utility units.

The original relaxed parser and the explicit strict parser both yield an action in 45 cases. They agree in 41/45 of those cases, with four switches in notice cases. One switch moves toward the optimum and three move away. Mean regret on the same 45 cases rises from 0.47198 to 0.48100, a difference of +0.00902. The three originally ineligible cases also yielded a legal action under the explicit prompt. Strict-to-strict agreement is undefined because the original strict parser accepted zero responses.

The archived relaxed parser with a wait fallback for the three ineligible cases yields 22/48 optimal decisions and 0.45854 mean regret over all 48 cases. With the legal early action as fallback it yields 21/48 and 0.46095. The explicit prompt's 0.45881 mean regret uses all 48 directly observed actions. These results describe the fixed synthetic panel and this checkpoint.

## Replay

From the repository root, run `python -B research_followup/prompt_clarity/study.py score` to verify the [capture metadata](capture.json) and [raw responses](raw.jsonl) and regenerate [results.json](results.json) offline. Python 3.11 or newer is sufficient. The scorer verifies the frozen request bodies and order, and applies the original strict and relaxed parsers to both arms. It reports every condition, the full-panel and stratum summaries, paired denominators, and fallback sensitivities.

The one-time acquisition used the same script with `freeze` and then `capture`. It checked the archived hashes of the llama.cpp binary and GGUF, launched one server on an available loopback port, recorded one attempt for each frozen request, and terminated that server after collection. The first preflight ended at a Windows platform metadata query before any server launch or completion request. The final freeze records the platform-metadata fix. The request wording, inputs and inference settings were identical across both preflights.
