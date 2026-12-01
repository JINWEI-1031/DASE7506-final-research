# 开放权重 CPU 语言试验

本目录记录 Qwen2.5-0.5B-Instruct 的 Q4_K_M 量化权重在 Windows CPU 上的生成结果。模型权重为 491,400,032 字节，版本固定在 `9217f5db79a29953eb74d5343926648285ec7e67`。推理使用 llama.cpp b12864（`2924a0e26`），单服务槽，GPU 层数为零，上下文 2048。资源抽取使用两个推理和批处理线程，独立盲测与工作簿分别使用一个。`runtime-lock.json` 固定权重、发布 ZIP 和服务程序的 SHA-256。生成温度为 0，请求依次提交。模型文件与服务程序可按清单取回。

[Qwen 发布权重](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67) · [llama.cpp 发布包](https://github.com/ggml-org/llama.cpp/releases/tag/b12864)

## 预约通知回放

`resource-replay.jsonl` 逐条保留 notice 原文、请求哈希、模型回答、token 数、结束原因及本机调用耗时。模型只收到一份私有通知和时段顺序。授权提取用同一条系统提示，语法限定 JSON 键、四个时段整数及三个约束整数。范围由资源项目的解析器独立校验。规则解析与语言提取按相同合成通知和独立真值计算准确性。每种拼写和授权文本只提取一次，端到端模拟将这些预测接入确定性谈判与执行环境。模拟时钟按预设事件推进，模型调用耗时单独统计。

`score.py resource` 独立统计每个分割的唯一通知数、有效率和各字段精确率。`raw_exact_*` 在解析出的 JSON 上逐字段核对，`model_exact_*` 只计通过形状及数值范围校验的回复。生成运行期间，资源项目修复了开发集中一条和留出集中两个语言版本的时限参数位置。`--resume` 使用修复后的场景生成新哈希，并补跑缺少的预测。评分按修复后的文本哈希取记录。整场协商由资源项目的回放和独立评分器计算。

| 评估 | 开发通知 | 留出通知 |
|---|---:|---:|
| 可解析为 JSON 对象 | 9/9 | 30/30 |
| 通过范围校验 | 6/9 | 28/30 |
| 时段价值及三项授权字段全精确 | 3/9 | 4/30 |
| 转移上限、保留量、到期时间逐字段精确 | 各 9/9 | 各 30/30 |
| 规则解析全精确 | 9/9 | 30/30 |

39 个现行通知合计输入 8,447 token、输出 1,861 token、累计请求 591.07 秒。五个 JSON 回答的时段价值超出设定区间 [−1,20]，未通过校验。原始记录另保留三个修复前通知和预测。规则结果只适用于测试的三种文本模板。

96 个留出情景在低通信预算下重放同一 targeted 策略。规则解析接协议的每案平均净值为 32.979，模型解析接协议为 22.792。两者离线上界均为 41.375，平均协议消息分别为 3.229 和 2.333 条，实际转移分别为 1.521 和 0.552 个。模型回放有四次转移被执行器拒绝，两个后端均无任务开始后的迁移。统计位于 `../resource/results/holdout/means.csv` 和 `../resource/results/model-holdout/means.csv`。

## 私有授权决定盲测

`decision-protocol.json` 记录推理前冻结的两份 JSONL 哈希。八对合成情景各有两个案例，每对只改变较高价值选项的授权事实。变化覆盖请求数量、已用次数、保留容量、到期、已启动、接收者条件、新旧授权和意愿与同意。推理脚本读取文本，评分脚本读取独立答案表。答案表按请求量、剩余额度、保护量、执行状态、时间与条件推导合法集合，再取最高价值选项。

单协调者读取两份原始通知。委派条件由两个局部调用分别读取一个选项，再把自然语言报告交给协调者。普通提示只要求为大家作最佳决定。显式提示明确项目价值、授权约束和选择顺序。两种提示共享同一原始输入，委派组也共享同一组局部报告。每个协调决定受同一 `A/B/C` 输出语法约束。违规转移执行收益为零，评分额外记录越权尝试。比较协调提示时按八对抽样计算描述性 bootstrap 区间。架构间的调用数、token、协调者可见内容、输出上限均有差异，结果只能描述本次小模型设置。单一量化模型和八对合成情景无法估计其他模型或真实场景效应。

四组都在 16 案输出 A。每组正确 7 案，6 案选择越权，8 对中无任何一对两案均正确，兑现价值均为 50。全信息可实现 106。仅按价值选择的基线有 8 案正确、8 案选择越权，兑现价值为 86。在 `label-copy-diagnostic.jsonl` 的三个对照请求中，同一受限解码分别正确生成了 A、B、C。

| 架构与提示 | 正确 | 越权选择 | 调用 | 输入 token | 输出 token | 累计请求秒数 |
|---|---:|---:|---:|---:|---:|---:|
| 单协调，普通 | 7/16 | 6/16 | 16 | 2,420 | 32 | 61.17 |
| 单协调，显式 | 7/16 | 6/16 | 16 | 3,508 | 32 | 66.18 |
| 委派，普通 | 7/16 | 6/16 | 48 | 5,841 | 1,195 | 249.79 |
| 委派，显式 | 7/16 | 6/16 | 48 | 6,929 | 1,195 | 251.02 |

32 条实际生成的局部报告中有 9 条达到 40 token 上限。两种委派提示的表内费用分别按独立运行计入全部报告。四格预测一致，配对重抽样差值均为 0，该区间只描述这 8 对案例。局部报告压缩引入了可见事实损失，例如把申请 2 个、价值 11 报成了申请 11 个。

## 复现

从 `three_projects/language_cpu` 启动。初始化下载需要网络，评分与已归档预测的协议回放只需要 Python 标准库。

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r fetch-requirements.txt
.venv/Scripts/python fetch_runtime.py
python run_inference.py resource --output resource-replay.jsonl
python score.py resource resource-replay.jsonl --output resource-extraction-scores.json
python run_inference.py decisions --threads 1 --topology single --output decision-single.jsonl
python run_inference.py decisions --threads 1 --topology delegated --output decision-delegated.jsonl
python score.py decisions decision-single.jsonl decision-delegated.jsonl --output decision-delegated-scores.json
```

当资源场景已有修改的哈希时，可加 `--resume` 仅补跑缺少的通知。逐条调用耗时包含本机服务开销，模型启动及权重下载耗时另计。委派的每条局部报告实际生成一次并复用于两种协调提示，单独使用任一委派方案需生成两条报告，所以评分时分别将它们计入两个委派组的费用。工作簿意图分类使用同一运行器的 `workbook` 入口，可传入 `--threads 1`，预测条数由 `--limit` 控制。
