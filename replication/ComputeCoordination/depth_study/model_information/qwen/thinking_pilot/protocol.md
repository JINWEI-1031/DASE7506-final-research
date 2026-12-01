# Qwen3.8 Flash thinking-mode pilot

This pilot compares the provider's thinking mode on and off within one model. It uses fresh stateless calls from the two frozen study panels. The earlier Qwen and DeepSeek outputs play no part in selection or inference for this contrast.

The information panel comprises six switch templates per seat and one template from each dominance type per seat. Each template supplies both joint-forecast worlds, for 32 prompts. The cost-transfer panel comprises one template from each of the four tariff profiles per seat. Each supplies all three prices, for 24 prompts. Select by ascending seeded SHA-256 within each seat and profile using the original frozen case labels. The request order hashes templates and prompts, keeps the arms adjacent within each pair and alternates which arm goes first within a template. The collector dispatches at most four paired tasks concurrently and sends the two calls in each task sequentially.

Both arms send the original exact message strings to the same official endpoint and model alias. Both use temperature 0.6, top-p 0.95, a 2,048-token total completion cap, text transport, strict parsing of the requested one-field JSON response, and streaming with usage. The request bodies differ only in the boolean thinking switch. Separate visible content is captured along with provider response identifiers, elapsed times, and token counts when supplied. The collector discards reasoning text from each provider chunk.

The information endpoint is the exact population-oracle action pair on the 12 switch templates. Report dominance controls separately. The cost endpoint is the exact population-oracle action triple over all three prices for each of the eight templates. Compute the paired thinking-on minus thinking-off expected-utility difference by template within each panel. Use whole templates for paired bootstrap intervals, and interpret them within this enriched, small synthetic design. A length-truncated, malformed, illegal or otherwise invalid response fails the corresponding exact-action endpoint. Show sensitivity on templates complete in both arms and bound all-template utility using each invalid response's minimum and maximum over its legal actions. These bounds leave the missing decisions unspecified.

The capture script regenerates the selection and all request hashes from the unchanged source locks and checks the committed freeze before sending. Run the following commands from the ComputeCoordination root.

    python depth_study/model_information/qwen/thinking_pilot/pilot.py --verify
    python depth_study/model_information/qwen/thinking_pilot/pilot.py --self-test

The optional live `--capture` mode uses the DASHSCOPE_API_KEY environment variable. Existing receipts are reused without refreshing their choices.

[Alibaba Cloud Model Studio API settings](https://www.alibabacloud.com/help/en/model-studio/qwen-api-via-openai-chat-completions)

