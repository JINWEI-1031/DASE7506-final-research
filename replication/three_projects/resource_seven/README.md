# Qwen2.5-7B 同条件补测

算力协调补测使用 Qwen2.5-7B-Instruct Q4_K_M，沿用 `resource_scale` 冻结的 39 条通知及结构化提取请求。9 条开发集通知和 30 条首次出现于留出集的通知分别回放到 64 份和 96 份合同。每个模型生成的报价同时供定向询价和本地重报两种协议使用。评分按真实报价、转移成本和消息记录独立重算。

工作簿补测使用 `workbook/extension` 中的 15 条文本及原始直接提示、授权提示。两种提示的标签分别驱动实际 XLSX 编辑，每条文本都执行 5 种协作者更新。逐次记录误写、多问、漏问、协作者更改保全及过期版本拒绝。每种提示有 15 次标签判断和 75 次执行试验。

## 算力协调结果

下表包括 30 条唯一留出通知，以及低价和高价预算下 96 份等缓存合同。净值为真实任务价值减交接成本，同一后端的两种协议在每份合同上都得到相同净值。

| 后端 | 全字段正确 | 单个时段值正确 | 校验通过 | 平均真实净值 |
|---|---:|---:|---:|---:|
| 规则 | 30/30 | 120/120 | 30/30 | 32.9792 |
| Qwen2.5-0.5B | 4/30 | 46/120 | 28/30 | 22.7917 |
| Qwen2.5-1.5B | 18/30 | 94/120 | 29/30 | 29.8958 |
| Qwen2.5-7B | 5/30 | 49/120 | 30/30 | 23.5104 |

7B 的四个时段分别答对 5、12、12、20 条。转移上限、保留量和到期时点各答对 30 条。按合同中反复出现的通知计，7B 全字段正确 20/400。7B 对照规则时有 40 份低价合同的净值下降，下降合计 1,075 单位。7B 定向询价在低价与高价条件下均有 32 份合同各省一条消息，64 份持平，每种制度合计少 3,904 字节。定向询价少发 24 次询问及 24 次回复，同时多发 16 次缓存推送。公开版本通知纳入预算后，28 份合同各少一条消息，68 份持平，合计少 3,756 字节，真实净值逐案相同。

在 `holdout:mixed_ownership_swap:02`，7B 只错读一条更新。B 在逻辑时点 7 给出的四时段真值是 `(14, 1, 18, 0)`，7B 依序输出 `(-1, 14, 1, 18)`，三个授权字段均正确。双方各发 4 条协调消息，规则驱动转移 3 个时段，净值 53。7B 驱动转移 1 个时段，净值 25。

## 工作簿磁盘验证结果

| 后端与提示 | 标签正确 / 15 | 执行正确 / 75 | 误写 | 多问 | 漏问 |
|---|---:|---:|---:|---:|---:|
| 0.5B 直接提示 | 5 | 55 | 0 | 20 | 0 |
| 0.5B 授权提示 | 6 | 57 | 16 | 2 | 6 |
| 7B 直接提示 | 5 | 55 | 18 | 2 | 10 |
| 7B 授权提示 | 7 | 59 | 14 | 2 | 10 |
| 词法规则 | 15 | 75 | 0 | 0 | 0 |
| 结构化授权 | 15 | 75 | 0 | 0 | 0 |

误写与漏问可在同一次试验发生。7B 两种提示各保全了全部 75 次协作者更新，并各拒绝了 15 次过期快照。举例来说，`r03` 同时提到原地址 C4 和 Transaction Fees。协作者移行后，应先确认哪一锚点控制写入。7B 的直接提示持原地址并写入 C4，授权提示跟随业务项并写入 C5，两次都绕过了必要的澄清。

## 从原始输出重新计分

在项目根目录执行。算力协调的重算需要留存的 0.5B、1.5B 和 7B 原始响应，不依赖模型权重或正在运行的模型。

```powershell
python -B three_projects/resource_scale/replay.py --split holdout --model-replay three_projects/resource_scale/results/qwen25_15b_cpu_replay.jsonl --extra-replay 'qwen_7b=three_projects/resource_seven/results/predictions.jsonl' --out three_projects/resource_seven/recomputed/coordination
python -B three_projects/workbook/extension/execute.py --official-zip three_projects/data/SpreadsheetBench2_public_example.zip --predictions three_projects/resource_seven/results/workbook/predictions.jsonl --out three_projects/resource_seven/recomputed/workbook
```

算力协调的 `summary.json` 分别报告各字段准确数和各预算制度下按合同配对的价值与消息变化。`paired_by_case.csv` 可定位价值损失合同，`parsing.csv` 可核对相应通知的提取结果，`traces.jsonl.gz` 可核对逐事件决策。`net_value` 是按真实价值扣除交接成本的净值，`net_less_all_communication_cost` 另外扣除全部通信成本。工作簿的 `summary.json` 按提示和事件汇总，`execution.jsonl` 保留文件级核验记录。

## 从头运行推理

使用 Python 3.11 及项目依赖。Windows CPU 版 llama.cpp 路径和摘要沿用 `resource_scale/runtime-lock.json`。

```powershell
python -m pip install -r three_projects/requirements.txt -r three_projects/language_cpu/fetch-requirements.txt
python -B three_projects/language_cpu/fetch_runtime.py
python -B three_projects/resource_seven/fetch.py
python -B three_projects/resource_seven/run.py all --threads 2 --out three_projects/resource_seven/results
```

`weights.json` 固定 Qwen 官方仓库提交和两个 GGUF 分片的 SHA-256。下载后两个分片保留在同一目录，由 llama.cpp 自动加载。默认本机端口 8758，使用一个请求槽，2048 token 上下文，温度 0，随机种子 7506。算力协调最多生成 100 token，沿用冻结的 JSON 语法并关闭提示缓存。工作簿最多生成 8 token，沿用原标签语法及缓存设置。原工作簿 0.5B 捕获用一个 CPU 线程，7B 命令用两个，跨模型用时仅对应本次记录的运行配置。

两个任务可以通过 `run.py resource` 或 `run.py workbook` 单独运行。重跑相同算力协调命令会续接已捕获的同一批请求，工作簿命令会从头捕获文本标签。若算力协调捕获包含 `request_error`，应从新的输出目录重跑以复核失败请求。重跑评分不修改原始响应和冻结数据。

## 三条留出请求的重新推理抽查

`recheck-lock.json` 固定从 30 条留出请求按 SHA-256 字符串字典序取前三的规则和选中项。该规则只使用请求摘要。固定样本时，7B 尚未生成入选的三条响应。已查阅的冻结顺序首条留出输出未进入样本。

```powershell
python -B three_projects/resource_scale/fetch_model.py
python -B three_projects/resource_seven/recheck.py --model both
```

分别新启动 7B 和 1.5B 本地进程，以原设置重新生成选中的三条请求。`recheck/7b.json` 和 `recheck/1.5b.json` 保存原始响应文本、模型名称、结束状态和逐项比较，运行时长不参与匹配。该抽查覆盖同一主机和冻结请求的三条样本。

两个模型的三个样本均逐字符重现原始响应，API 模型名称和结束状态也逐项匹配。另在全新输出目录重算了正式留出评分，2,304 条轨迹和 1,600 条通知实例生成的七份文件与 `paired/` 中的版本逐字节一致。
