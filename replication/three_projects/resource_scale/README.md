# 等缓存的 Qwen2.5 参数规模复验

这项实验测量解析质量变化传到算力调拨结果后的影响。模型只读私有资源通知，输出四个槽值、累计可转让数量、保留数量和授权有效期。两种确定性调拨策略共用每个解析臂的结构化结果、版本推送逻辑和授权账本。实验设计与判读口径见 [DESIGN.md](DESIGN.md)。

## 留出结果

1.5B 在 96 份留出合约上恢复了约七成的 0.5B 平均净值缺口。相同解析和缓存规则下，1.5B 的定向调拨与本地重投在每案净值上相等，低、高预算制度下定向调拨每案少 0.333 条协议消息。与模板规则相比，1.5B 在 20 份合约上仍损失净值。

| 解析来源 | 结构有效 | 完整通知正确 | 四槽合计正确 | s1 / s2 / s3 / s4 正确数 |
| --- | ---: | ---: | ---: | ---: |
| 模板规则 | 30/30 | 30/30 | 120/120 | 30 / 30 / 30 / 30 |
| Qwen2.5-0.5B | 28/30 | 4/30 | 46/120 | 13 / 6 / 11 / 16 |
| Qwen2.5-1.5B | 29/30 | 18/30 | 94/120 | 28 / 25 / 18 / 23 |

按各通知在合约中的出现次数加权，1.5B 完整正确 316/400、逐槽正确 1,420/1,600，0.5B 为 48/400 和 612/1,600。1.5B 的一条唯一通知未通过槽值范围校验，共影响四条实例。两模型在通过结构校验的留出通知上均正确提取了累计转让数量、保留数量和授权有效期。

| 预算制度 | 解析来源 | 定向调拨净值 | 本地重投净值 | 定向调拨消息 | 本地重投消息 |
| --- | --- | ---: | ---: | ---: | ---: |
| 低、高 | 模板规则 | 32.979 | 32.979 | 3.813 | 4.146 |
| 低、高 | 0.5B | 22.792 | 22.792 | 3.000 | 3.333 |
| 低、高 | 1.5B | 29.896 | 29.896 | 3.729 | 4.063 |
| 高、公开版本计入预算 | 模板规则 | 32.479 | 32.479 | 3.667 | 3.917 |
| 高、公开版本计入预算 | 0.5B | 22.792 | 22.792 | 3.000 | 3.292 |
| 高、公开版本计入预算 | 1.5B | 29.396 | 29.396 | 3.583 | 3.833 |

1.5B 的定向策略在低、高制度下有 32 份合约少发消息，其余 64 份净值和消息均与本地重投相等。场景族重采样得到消息差的 95% 区间为 [−0.583, −0.083]。公开版本计入预算时，每案少 0.250 条消息，区间为 [−0.500, 0]，24 份合约少发消息，其余 72 份相等。

低、高制度下，将同一策略从 0.5B 换成 1.5B，每案净值平均增加 7.104，消息增加 0.729。在 96 份合约上，1.5B 每个策略发出并完成 63 个转让订单，0.5B 各发出 28 个、完成 24 个，模板规则各完成 67 个。1.5B 低、高制度的平均净值还比规则低 3.083，损失来自 8 份收方未出现、8 份混合归属交换和 4 份临近槽来不及调拨的合约。低制度加入公开版本消息后，1.5B 定向和本地重投分别平均发送 5.896 和 6.229 条消息。扣除通信费用后，两者分别保留 29.601 和 29.584 单位净值。

开发集的 9 条唯一通知中，1.5B 完整正确 7 条、逐槽正确 28/36，0.5B 为 3 条和 18/36。开发集 64 份合约、3 种制度、2 种策略的 384 条结果中，1.5B 的净值和消息逐条等于规则对照。结论限于冻结合成合约、当前提示和这两个小型量化检查点。实际推理时间与模拟调拨时钟分别计量。

## 离线重算

从项目根目录运行。命令使用 Python 3.11 标准库、冻结基准和保存的原始模型输出。

```powershell
python -B three_projects/resource_scale/replay.py --out three_projects/resource_scale/recomputed
```

产物包括逐案逐策略的 `cases.csv`，逐通知逐槽的 `parsing.csv`，逐案差额和配对汇总，按开发集和留出集分别统计的 `summary.json`，以及独立计分验证过的压缩事件轨迹 `traces.jsonl.gz`。原始模型响应连同完成原因、token 数和耗时保存在模型回放文件中。开发集有 9 条唯一通知，留出集有 30 条，分别回放到 64 和 96 份合约。

- [汇总结果](results/summary.json)
- [逐案配对差额](results/paired_by_case.csv)
- [逐通知解析结果](results/parsing.csv)
- [1.5B 原始输出](results/qwen25_15b_cpu_replay.jsonl)
- [历史 0.5B 原始输出](../resource/data/qwen25_05b_cpu_replay.jsonl)

要在相同留出集加入另一模型，把以同一冻结输入捕获的原始 JSONL 交给 `--extra-replay`。可重复使用该参数，每个模型和命令中先出现的解析臂都会形成同策略的配对。

```powershell
python -B three_projects/resource_scale/replay.py --split holdout --extra-replay 'model_label=path/to/other_model.jsonl' --out three_projects/resource_scale/recomputed
```

## 本地重跑 1.5B 推理

模型源是 Qwen 官方 GGUF 仓库的固定提交 `91cad51170dc346986eccefdc2dd33a9da36ead9`，量化为 Q4_K_M。模型文件 1,117,320,736 字节，SHA-256 为 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`。原始运行环境复用 `language_cpu` 中的 llama.cpp b12864 Windows CPU 程序。下载链接和主程序哈希见 [runtime-lock.json](runtime-lock.json)。[Qwen 官方权重](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf)

```powershell
python -B three_projects/resource_scale/fetch_model.py
python -B three_projects/resource_scale/capture.py --output three_projects/resource_scale/recomputed/qwen25_15b_cpu_replay.jsonl --threads 2
python -B three_projects/resource_scale/replay.py --model-replay three_projects/resource_scale/recomputed/qwen25_15b_cpu_replay.jsonl --out three_projects/resource_scale/recomputed
```

如果需要恢复中断的捕获，重复同一推理命令并加 `--resume`。默认端口是本机 8757。程序校验模型和运行程序的 SHA-256。运行时把 API 限制在回环地址，使用一个并发槽、两个 CPU 推理线程、2048 token 上下文、零 GPU 层、关闭预热，解码温度 0、种子 7506、最多生成 100 token、关闭请求提示缓存。推理保存 Windows 进程的峰值工作集，用于估算实际内存占用。工作集会受到系统页缓存和并发负载影响。

本次启动到退出耗时 782.7 秒，含模型和运行程序校验。39 个请求均正常停止，零请求异常或截断。30 条留出通知合计 521.3 秒，平均每条 17.38 秒，含提示处理的输出吞吐为 2.51 token/秒。服务端日志在 39 条上的纯生成吞吐为 3.41 token/秒。服务端峰值工作集约 1.81 GB（1.68 GiB）。历史 0.5B 留出回放平均 15.57 秒、含提示 3.01 输出 token/秒。两次吞吐记录来自不同时段的运行负载。[1.5B 运行记录](results/qwen25_15b_cpu_replay.runtime.json) · [服务日志](results/qwen25_15b_cpu_replay.server.log)
