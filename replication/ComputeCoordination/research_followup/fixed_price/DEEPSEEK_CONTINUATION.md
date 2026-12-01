# DeepSeek administrative continuation

The first hosted session lost access to its Windows session-metadata destination during a file rename. At the time of failure, the append-only ledgers contained 19 DeepSeek claims, each with a corresponding HTTP 200 response, and two timed-out Qwen attempts on one assigned condition. The original request freeze and both ledgers remain intact.

This continuation selects precisely the DeepSeek request hashes absent from the original attempt ledger. The remaining 13 request bodies appear in their original order and use the same official endpoint, model alias, price, prompt and decoding settings. Existing attempts are reconciled by identity before collection. This rule uses dispatch metadata alone and creates no replacement requests. Qwen's original stop applies.

The collection stores its own claim and response ledgers. It inherits the original same-condition retry, provider stop, timeout and credential handling rules, with two DeepSeek retries available because the first session used none for DeepSeek. The continuation writes final session metadata once, using a new file. A repeated invocation cannot reopen the continuation ledgers for dispatch. Report original results and combined results separately, preserving the continuation's timing and provider model aliases.

This administrative exception was authorized after the interrupted session and was locked before the continuation started.
