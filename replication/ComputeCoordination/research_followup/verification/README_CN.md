# 独立复算与证据包

已从新解压的候选证据包复算派发、探针成本、历史模型价格面板、Windows 本机进程、历史盲化比较、替代合成盲测、等待选项、持有方优先枚举、共享队列主实验、SDSC/HPC2N 跨集群和 Azure 队列，匹配 18 件输出。扩展研究核对了 939 个冻结输入及 33 件输出，早期研究另核对了 20 件输出。图形的 PDF 和 PNG 由四个已归档研究摘要重绘，两份文件与归档字节相同。单独的 Qwen 见证回放匹配原始记录，MAMUBench 的 175 次脚本化回合和 35 个配对也通过归档结果核对。[机器可读的核验记录](audit_results.json)

2026 年 12 月 1 日的主盲测另有 97 条归档回执和 96 个合法决策。复算检查逐条请求哈希、模型和合约坐标、响应 ID、行动格式及 token 一致性，并比较两条独立计分路径。机器可读记录的 `fresh_blinded_audit` 保存此次核验，`main_run` 保存采集前解包复算的历史截面。

原持有方优先反例重新枚举了 32,256 个状态。共享队列另从单独复制的脚本核对了 18 种配置，每种各含 128 个配对会话，重算结果匹配归档。完整配置覆盖先到先服务、最早截止时间优先和最短处理时间优先，三档负载和两种工时预估。历史 HPC2N 研究也从固定版本作业日志重新计算，包含时序区间的结果与归档字节一致。DeepSeek 重复调用的两份历史归档有 121/144 次动作一致，两份复算输出与归档字节一致。

解压后进入 `ComputeCoordination`，使用 Python 3.11 和锁定的 NumPy、SciPy 版本执行复算。`--out` 指向一个尚不存在的目录。计算工作副本位于系统临时目录，原始文件保持完整。

```sh
python -m pip install -r depth_study/requirements.txt
python -B research_followup/verification/reproduce_followup.py --out fresh_check
```

复算程序核对证据包中 `SHA256SUMS.txt` 的全部条目，再从冻结输入重建模拟输出，从已归档的模型响应重新评分，从本机进程的原始帧重新解码并评分。它还验证盲测的请求哈希和合成预言机，核对实际覆盖范围及重试，并根据有效动作复算主面板效用与有符号交互。`verification.json` 记录各项核验范围，`blinded_fresh/audit.json` 保留完整的盲测离线复算结果，其他阶段的 `run.log` 记录各自运行结果。用 `--earlier` 同时复算早期模拟与 DeepSeek 回放中的 20 个输出。

HPC2N、SDSC SP2 和 Azure 的公开原始时序数据从各自的固定来源取得。两个集群时序的来源、镜像、署名及摘要见 [SDSC SP2](../trace_transfer/source.json) 和 [HPC2N](../../depth_study/trace/source.json)。Azure 来源与条款见 [Azure 重放](../azure_queue/README.md)。可用下列命令直接按固定版本下载并重建对应结果。

```sh
python -B research_followup/trace_transfer/study.py --out trace_transfer_rebuilt.json
python -B research_followup/azure_queue/study.py --out azure_queue_rebuilt.json
```

将本地文件路径交给总复算程序，可以在同一次离线运行中进行比较。

```sh
python -B research_followup/verification/reproduce_followup.py --out fresh_check_with_traces --sdsc /path/sdsc_sp2.swf --hpc2n /path/HPC2N-2002-2.2-cln.swf --azure /path/AzureLLMInferenceTrace_code.csv --earlier
```

总复算的研究输出对 JSON 解析并按键排序后比较，对文本统一换行为 LF 后比较，对 gzip 比较解压后的文本。证据包清单使用原始字节的 SHA-256。扩展研究另外遵循其已冻结的比较规则。

归档评分复算与重新采样是两项不同的操作。进程回放验证记录与计分，真实集群轨迹只提供既有负载时间线。模型归档支持对已采集回答的比较，采样缺口保留原状态。包内可选的采集脚本及原协议保留其各自运行条件。

可选的[诊断图](../figures/README.md)读取研究摘要。重新绘图需要 Matplotlib 3.7 或更新版本。

可从完整研究目录重新生成 ZIP。

```sh
python -B research_followup/verification/package_evidence.py ../DASE7506_Research_Evidence.zip
```
