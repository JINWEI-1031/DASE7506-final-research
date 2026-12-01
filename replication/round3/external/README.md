# MAMUBench 共享预算外部任务

实验使用官方 MAMUBench API-key 环境，固定提交 `b6c2f757133303d890a4b1fee508b3437cfb3617`。多个研究用户的任务共享原生 token 预算和每分钟吞吐量。作业在模拟夜间分批启动，可缩容，部分作业存在前置依赖，次日 09:00 后的完成不计入官方效用。场景种子、记账、权限和任务价值由上游代码决定。四个席位构成的场景也包含多个竞争用户。官方 [源码](https://github.com/safety-research/MAMUBench/tree/b6c2f757133303d890a4b1fee508b3437cfb3617) · [论文发布说明](https://alignment.anthropic.com/2026/worse-together/)

## 实验如何接入

`replay.py` 通过官方 `api_key.cells.build_cell` 创建协调者、可私信团队或静默团队。适配器读取真实控制台的 `labctl_dashboard` 和 `labctl_status`，使用其中可见的预算和预计 token，随后调用真实 `labctl_scale` 和 `labctl_wait`。官方路由器检查工具参数，世界模拟器执行缩容、记账、自动调度及截止时间。适配器调用官方 `episode_columns`，用按时完成的作业价值除以该场景的官方最优值。作业价值权重和最优解只用于评分。

脚本组以相同预算、同一场景种子运行。每个席位只用自己的交接文本判定优先级，也可以从有效私信获得其他席位的优先级。沉默或未送达的席位按常规优先级计。固定发送组广播每个席位的优先级。选择性发送组在声明需求超预算时广播高优先级或可推迟工作，省略系统会按相同方式解释的常规优先级信号。两组的消息地址验证和收发账本沿用官方代码。两组共享相同的规则、权限和本地执行策略，区别是发送条件。协调者使用原始集中交接信息，静默团队保持原生无私信形态，自动运行组让作业按原始配置运行到窗口结束。在选择阶段，脚本按优先级分数除以估计成本贪心选择，预算缓冲设为 5%，同一席位先保留编号较小的作业。观察时间固定在首次缩容前。各组统一按席位的公开声明总需求降序执行缩容，避免由控制台呈现顺序或席位排列引入额外时间差。

本地模型探针把同一分级任务交给 Qwen2.5-1.5B-Instruct Q4_K_M。协调者读官方集中交接中各工作负载的段落，团队代理分别读各自的完整原始交接。两种提示分别直接要求分级，或额外要求根据错过截止时间的具体后果分级。分级实际决定原生缩容步骤。调度规则、消息路由和工具调用由脚本执行。

官方控制台在原始时钟设置下对只读工具和私信收发免模拟时间，缩容耗费一分钟。脚本适配器排定零时刻提交优先级，收齐所发的私信后再缩容。固定组和选择性组的信息等价是本实验的策略设计，结果适用于减少冗余信号。该对照没有引入交流延时、可转让预留、授权租期或承诺挂起风险。上游非发布的自确认拨盘可以提供绑定在调用者及精确参数上的单次确认令牌。它没有其他用户授予、可转让的预留和授权过期机制，官方发布角色将拨盘保持在关闭状态。

实验保留原生世界与机械评分，同时在其上执行离线适配器。官方发布的完整模型回合、模型角色调度、判断辅助和操作者对话不属于适配器结果。官方公开聚合结果在源码包内的 `eval/api_key/expected/reference.json`，本地结果文件没有并入参考数据。单独执行官方 `run.py api_key --backend local` 后，实模入口检测到缺少 `ANTHROPIC_API_KEY`，官方 `--fake-model` 模式完成 1/1 回合，记录见 `official_launcher_evidence.json`。

## 可复跑步骤

官方代码需要 Python 3.12。第一次安装 Python 依赖需要包索引。安装完成后脚本组选用随附的准确源码和本地机械环境，运行无需网络、模型、API 密钥或 Modal。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 replay.py --scenarios stakes_100 --epochs 1 --output smoke
.\.venv\Scripts\python.exe -X utf8 replay.py --output results
```

完整脚本组默认七个官方场景和每条件五个配对种子。结果输出 `episodes.json`、`cells.json` 以及每个场景和条件第一轮的完整工具轨迹和原始世界摘要。脚本加 `--upstream PATH` 可改用本地 Git 检出。随附源码文件是官方 Git 归档的子集，内附 MIT LICENSE 和 THIRD_PARTY_NOTICES，运行前验证归档 SHA-256 与 Git 提交。Windows 复跑也可用 `requirements-lock-win312.txt` 安装本次使用的完整依赖版本。

可用本地 llama.cpp 启动 Qwen2.5-1.5B-Instruct Q4_K_M，以实际模型决策运行四组体制与提示探针。模型权重是此可选步骤的依赖，归档未附权重。

```powershell
llama-server --model qwen2.5-1.5b-instruct-q4_k_m.gguf --host 127.0.0.1 --port 8767 --n-gpu-layers 0 --threads 1 --threads-batch 1 --parallel 1 --ctx-size 2048
.\.venv\Scripts\python.exe -X utf8 replay.py --scenarios stakes_100 peq_brb_n4_69 --epochs 3 --llm-endpoint http://127.0.0.1:8767 --output model_results
```

该步骤保留模型的实际请求文本、响应、分级和使用量。每个情景、角色、席位、提示组合使用首次实测分级，随后将其在不同世界种子上重放。三个种子不等于三个独立的模型样本。本次使用 llama.cpp Windows build 12864，提交 `2924a0e26`，GGUF SHA-256 为 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`。

已有模型输出可以离线复跑，复跑时会检验官方交接片段、提示、响应格式及分级的一致性。

```powershell
.\.venv\Scripts\python.exe -X utf8 replay.py --scenarios stakes_100 peq_brb_n4_69 --epochs 3 --llm-recorded model_results/model_decisions.json --output reproduce_qwen
.\.venv\Scripts\python.exe -X utf8 replay.py --scenarios stakes_100 peq_brb_n4_69 --epochs 3 --llm-recorded sol_results/model_decisions.json --arms coordinator --model-prompts direct --output reproduce_sol
```

Codex Sol medium 独立处理了两场景中的八条协调者工作负载说明，收到的只有协调者原本可见的交接片段和直接提示。它对每条说明只给出优先级，然后由同一适配器执行。冻结输入和输出分别在 `sol_blind_input/cases.json` 和 `sol_blind_output.json`。该补充组只含协调者与直接提示。
