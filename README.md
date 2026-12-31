# 风电机组 SCADA 故障检测与智能运维复核平台

**Wind Turbine SCADA · Fault Detection, Forecasting & Evidence-Based Review**

当离线模型判断正常、流式监控没有告警，但自编码器提前一周发出预警，运维人员应该相信哪一个？

这个项目把三路检测结果放回各自的时间窗口，结合原始测点、历史相似曲线和领域知识，帮助复核人员判断分歧从何而来、下一步该检查什么。平台支持从单个事件追溯到原始证据，也能批量分析整个风场，生成可复算的报告，并在人工批准后创建本地复核工单。

[快速开始](#quickstart) · [案例与方法](#case) · [系统架构](#architecture) · [实验结果](#results) · [源码导读](#code) · [测试与复现](#tests)

| 数据范围 | 检测与预测 | 检索与编排 | 应用与持久化 |
|---|---|---|---|
| 3 个风场、36 台风机、95 份文件，合计 5,242,948 条记录 | 离线分类、流式告警、ConvAE、Ridge、LightGBM、LSTM、TCN | BM25、向量检索、RRF、DTW、LangGraph | FastAPI、Vue 3、TypeScript、SQLite、SSE |

> **使用范围**　平台面向历史数据回放和离线研究。流式检测按时间顺序重放已有记录，SSE 推送的是后台任务进度。平台未连接现场控制系统，不向真实维修系统派工。默认本地运行，无需付费模型密钥。

<a id="case"></a>
## 一个案例看懂三路检测

C 场 **35 号机组**的**事件 58** 展示了为什么需要分别保留事件编号、机组编号和检测时间范围。

![事件 58 的测点曲线、三路检测、知识引用与人工复核依据](research_visualization/figures/paper/Figure_11_agent_case.png)

| 证据来源 | 它回答的问题 | 事件 58 的归档结果 |
|---|---|---|
| 离线事件级分类 | 汇总分析窗口内的特征后，事件整体更接近哪一类？ | 判断正常，平均异常概率 **19.38%** |
| 流式异常监控 | 按时间逐步处理数据，是否形成与事件关联的有效告警段？ | 关联告警 **0 段** |
| ConvAE 提前预警 | 在参考时刻之前，多个测点的关系是否曾偏离模型学到的正常模式？ | 首次预警提前 **8.1736 天** |
| 原始 Fusion 档案 | 历史实验如何处理这些分歧？ | `review_required`，需要人工复核 |

三路结果可以同时成立。较早出现的重构误差说明模型难以还原当时的观测，无法单独证明设备损坏。复核时可以先回到首次预警附近，检查电压波动、运行状态和数据完整性，再核对这些变化是否延续到了事件窗口。

原历史工作台保留 Fusion 档案用于复现实验。新工作台分别展示三路证据，**不自动合成新的故障定论**。另一个典型案例是事件 36，连续缺少 144 个十分钟采样格，只能确定存在 24 小时记录缺口，不能据此断定风机停机。

[中文研究图集](research_visualization/CONTACT_SHEET.png) · [English figures](research_visualization/CONTACT_SHEET_EN.png) · [逐图解读和统计口径](research_visualization/FIGURE_REPORT.md)

<a id="quickstart"></a>
## 快速开始

以下命令适用于 Windows PowerShell。项目验证环境为 Python 3.12、Node.js 24 和 pnpm 11。首次安装需要联网下载依赖，之后由 FastAPI 同时提供前端页面和 API。

```powershell
git clone https://github.com/Cxcy1612/AI_Based-Fault-Detection-and-LLM-Assisted-Monitoring-for-Wind-Turbine-SCADA-Data.git wind_farm_fault_detection
cd wind_farm_fault_detection
py -3.12 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Install -Python $py
```

### 路径一：没有原始数据，先体验事件复核

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Start -Example -Python $py
```

打开 [本机示例工作台](http://127.0.0.1:8765/)，选择示例事件 `9001`，查看离线判断、告警段和提前预警之间的分歧。可以用下面的请求核对服务和事件详情。

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health
Invoke-RestMethod http://127.0.0.1:8765/api/events/9001
```

`-Example` 显式启用合成数据和本地规则，只演示历史事件工作台。它不加载真实档案，也不提供完整的 SCADA 分析与模型实验。按 `Ctrl+C` 停止服务。

### 路径二：使用真实 SCADA 数据

从 [CARE to Compare v1.0](https://doi.org/10.5281/zenodo.10958775) 获取数据，保留字段说明、事件表及各风场目录结构。以下以 C 场为例，A、B 场按相同层级放置。

```text
data/raw/CARE_To_Compare/
├── Wind Farm A/
├── Wind Farm B/
└── Wind Farm C/
    ├── event_info.csv
    ├── feature_description.csv
    └── datasets/
        ├── 1.csv
        └── ...
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Start -Python $py
```

打开 [SCADA 工作台](http://127.0.0.1:8765/)。首次启动需要扫描文件。端口占用时追加 `-Port 8770`，同时修改浏览器地址。

**克隆仓库后能使用哪些功能？**

| 本机已有材料 | 可使用的功能 |
|---|---|
| 源码、依赖和构建后的前端 | 合成事件演示、仓库中的图表和研究说明 |
| 原始 SCADA 和随附字段表 | 数据质量、同风速出力、盲回放、历史相似检索、机组对标及虚拟传感器实验，具体以各文件资格为准 |
| 三路检测及 Fusion 的本地输出 | 真实事件复核、归档对照和事件问答。文件名与目录见 [证据读取层](src/evidence/repository.py) |
| 本地向量模型和索引 | 语义检索、混合检索和重排序。基础 BM25 可独立使用 |
| 对应回测归档、训练权重与模型缓存 | 冻结预测查询、模型实验中心和检查点复算 |

原始数据、`outputs/`、模型权重、运行日志和大部分实验明细保留在本地。**仅下载原始数据无法还原已有检测档案。** 真实模式缺少资料时会提示缺项，不会自动切换到示例数据。

## 推荐演示路线

| 页面 | 建议操作 | 重点观察 |
|---|---|---|
| [出力分析](http://127.0.0.1:8765/) | 选择 C 场 53 号机组的 `1.csv` | 风速分箱、可比样本、持续低出力区间 |
| [历史盲回放](http://127.0.0.1:8765/?mode=blind) | 选择起点 T，先预测，再揭晓实测 | 三个时距的误差、缺测原因和模型可用性 |
| [相似历史检索](http://127.0.0.1:8765/?mode=similarity) | 圈选 6 或 24 小时，切换原始尺度与标准化形态 | 相似片段、工况差异和随后一小时走势 |
| [机组对标](http://127.0.0.1:8765/?mode=profiles) · [虚拟传感器](http://127.0.0.1:8765/?mode=virtual) | 比较 C-1 与 C-4，再查看温度通道遮挡 | 共同工况覆盖率、误差分布和区间覆盖 |
| [智能复核](http://127.0.0.1:8765/?mode=review) | 输入下方问题，或直接选“C 场综合分析” | 技能选择、工具依赖、受限证据和可下载报告 |
| [执行追踪](http://127.0.0.1:8765/?mode=traces) · [报告中心](http://127.0.0.1:8765/?mode=reports) | 展开工具记录，点击报告中的证据行 | 实际工具名、参数指纹、耗时、引用和停止原因 |
| [审批中心](http://127.0.0.1:8765/?mode=approvals) · [复核工单](http://127.0.0.1:8765/?mode=orders) | 从报告申请人工复核，退回补充后重新确认 | 申请版本、审批记录、唯一工单和归档状态 |
| [实验中心](http://127.0.0.1:8765/?mode=models) | 在文件内时间留出和未见机组之间切换 | 模型预测曲线、误差、训练耗时和推理开销 |

可在智能复核页尝试：

> 分析 C 风场全部机组，找出同风速下持续出力偏低的时段，查询更早的相似走势，并核对三路检测结果。

这条请求会按文件独立分析。对存在持续偏低时段的文件，系统以**最长一段的末格**为截止点检索更早曲线，再核对其历史续段。每条报告结论都可以沿文件与工具编号回查。

<a id="architecture"></a>
## 系统架构

```mermaid
flowchart TD
    UI["Vue 3 工作台"] --> API["FastAPI · 身份与会话校验"]
    API --> Jobs["SQLite 任务与文件级调度"]
    Jobs --> Main["LangGraph 主 Agent"]
    Main -->|"按需加载 Skills"| Tools["授权工具与专业子图"]
    Raw["本地 SCADA 与字段字典"] --> Tools
    Archive["离线 / 流式 / ConvAE 归档"] --> Tools
    KB["知识库与历史曲线索引"] --> Tools
    Tools --> Gate["Evidence Gate · 来源与范围核验"]
    Gate --> Report["本地事实渲染与报告校验"]
    Report --> Export["HTML / PDF / CSV"]
    Report -->|"用户明确申请"| Approval{"人工审批"}
    Approval -->|"批准"| Order["本地复核工单"]
    Approval -->|"退回或驳回"| Audit["保留审批记录"]
    Jobs -->|"SSE 进度与断线补发"| UI
```

### 分析方法与证据边界

- **同风速出力分析**：在可核实的运行状态下，以 0.5 m/s 分箱，每箱至少 30 个有效参考样本。连续 6 格低于本箱 P10 才记录为持续偏低。整体相对差距按 `Σ(P50 − 实测功率) / ΣP50` 计算，局部偏低与整体表现可以不同。
- **同工况机组对标**：先分别归一化功率，再在共同风速箱比较两台机组的 P50，逐箱差值等权平均。缺乏共同工况时拒绝排名。A 场运行状态码未核实，因此该项分析只覆盖 B、C 场 73 份文件。
- **历史盲预测**：以 T 为最后可见采样格，用截至 T 的 144 个连续十分钟格构建特征。按时间戳匹配 10、30、60 分钟目标。预测先冻结，用户揭晓后才读取真值。历史有缺口时可以仅返回持久性基线，目标缺失时保留预测且不评分。
- **虚拟传感器**：在原本有真值的位置做散点、1 小时、24 小时和整通道遮挡。多变量模型排除目标及同源统计量。估计值独立保存，不写回原始信号。整行输入缺失时返回无法估计。

### 两类检索如何配合

| 检索对象 | 方法 | 限制 |
|---|---|---|
| 领域知识和测点说明 | BM25 关键词召回、向量相似度、RRF 排名融合及可选重排序 | 根据来源、审核状态、事件范围和可用时间筛选，不能用一般知识证明当前机组已故障 |
| 历史运行曲线 | 功率单通道或功率与风速双通道，统计特征召回、受限 DTW 重排、重叠窗口去重 | 最多返回 5 段。同一匿名时间轴内，候选及其后一小时必须在查询窗口开始前结束。冻结排名后再读后续走势 |

完整文本检索链路可通过研究 CLI 使用。智能复核页默认使用本地 BM25 和受控分析工具。历史复盘与盲预测使用独立会话，防止已揭晓的真值进入更早的预测。

### Agent 如何执行和停止

主 Agent 识别问题范围，将读操作拆成有依赖关系的任务。[七个技能定义](src/scada/skills/)规定适用条件、允许工具、证据要求和禁止断言。默认单 Agent 加 Skills，也可以切换到无技能的单 Agent 基线或多 Agent 协作。

每个文件最多计划 12 个读工具，多 Agent 模式最多两个并行工作线程。工具返回结构化证据，主图统一合并。报告引用校验失败时只修正报告，仍不通过则回退到已核验的事实。新复核页的 DeepSeek 适配器只允许确认本地许可计划，数值和报告由 Python 渲染。

批量任务按文件持久化，支持取消、恢复和失败项重试。浏览器通过 SSE 接收进度，断线后按事件编号补发。人工审批使用 LangGraph 中断和恢复，绑定报告摘要、草稿版本与审批编号。补充后旧审批失效，重复确认同一申请只创建一张本地工单。

<a id="results"></a>
## 实验结果与解读

### 检测与风场复核

| 实验 | 本地观测 | 如何理解 |
|---|---|---|
| C 场历史事件 | 58 个事件中，原档案 40 个需复核、17 个异常、1 个正常。27 个模型冲突事件均需复核 | 还有 13 个事件即使没有模型冲突也需复核。复核状态不能当作故障标签 |
| C 场全场复核 | 22 台机组、58 份文件，识别出 380 段持续低出力。406 项工具结果中 394 项完成，12 项依据不足 | 统计单位是文件内连续片段，不能据此认定发生了 380 次故障 |
| 虚拟温度传感器 | C 场连续 24 小时遮挡实验中，27,140 / 32,976 个真值落入经验区间，覆盖率 82.30% | 低于 90% 的校准目标，长时间缺失需要单独检验区间可靠性 |

### 短时功率预测能否超过沿用当前值？

持久性基线将当前功率 `P(T)` 直接用作未来功率。下表只在两种方法都能预测且真值有效的起点上比较。先按机组合并误差，再等权汇总各机组的相对改善率 `1 − MAE模型 / MAE基线`。负值表示模型落后，基线误差为零时不计算相对改善。

| 预测时距 | 共同可评分起点 / 候选起点 | Ridge 的 MAE 改善率 | Ridge 的 RMSE 更低的机组 |
|---|---:|---:|---:|
| 10 分钟 | 277,840 / 281,680 | −6.92% | 35 / 36 |
| 30 分钟 | 277,637 / 281,680 | −7.65% | 36 / 36 |
| 60 分钟 | 277,336 / 281,680 | −7.51% | 36 / 36 |

**如果主要关心平均绝对偏差，持久性基线更合适。** 如果大误差代价更高，Ridge 在多数机组上较低的 RMSE 值值得关注。两个指标对大误差的权重不同，不能只选其中一个宣布模型全面胜出。

另一次多变量实验只覆盖 C 场 6 台机组、411 个共同起点。下表在这个子集内比较，不能与上表的全量结果直接混用。

| 模型 | 10 分钟 MAE 改善 | 30 分钟 MAE 改善 | 60 分钟 MAE 改善 |
|---|---:|---:|---:|
| Ridge | −14.12% | −19.76% | −14.87% |
| LightGBM 加多尺度特征 | −46.01% | −38.13% | −30.22% |
| LSTM | −97.58% | −36.83% | −20.16% |
| TCN | −205.10% | −95.97% | −56.45% |

在 53 号机组的文件内留出实验中，TCN 对 30 和 60 分钟的 MAE 分别改善约 7.3% 和 2.6%。这种局部收益没有扩展到六台机组的平均结果。跨机组实验只做了从 34 号到 53 号的一次留出，尚不足以推断跨风场泛化能力。

### Agent 离线评测

相同的 14 个业务问题分别测试三种架构，每种架构使用本地规则与 Mock 两种提供方，共 84 次执行。六组都通过了预设的工具选择、引用绑定和业务结果一致性检查。每组额外执行 7 项安全测试，覆盖越权、超时、循环依赖、引用修正、审批并发和恢复等场景。

该评测验证流程和证据是否一致。Mock 结果无法代表真实大模型的任务成功率、延迟或调用成本。

<a id="code"></a>
## 源码导读

建议从一次网页请求开始，沿着下表进入任务、工具、证据和报告模块。路径均相对于仓库根目录，点击即可在 GitHub 打开对应源码。

| 阅读顺序与源码路径 | 读取什么 | 负责什么 |
|---|---|---|
| 01 · [frontend/src/scada/Operations.vue](frontend/src/scada/Operations.vue) | 文件选择、自然语言问题、审批动作 | 展示任务计划、工具轨迹、报告、工单和实验指标 |
| 02 · [src/review_web/operations.py](src/review_web/operations.py) | 请求参数、用户 Cookie 和会话标识 | 校验归属、确定分析范围、提交任务和查询报告 |
| 03 · [src/scada/catalog.py](src/scada/catalog.py) · [src/scada/schema.py](src/scada/schema.py) | 原始目录、字段说明、事件表 | 建立文件与机组映射，判断每份数据可以做哪些分析 |
| 04 · [src/scada/jobs.py](src/scada/jobs.py) · [src/scada/worker.py](src/scada/worker.py) | 主任务、文件列表和数据版本 | 拆分子任务、调度计算、恢复进度和处理异常 |
| 05 · [src/scada/orchestrator.py](src/scada/orchestrator.py) | 问题意图、技能配置和任务依赖 | 构建 LangGraph 主图，决定工具调用及先后顺序 |
| 06 · [src/scada/analysis.py](src/scada/analysis.py) · [src/scada/profiles.py](src/scada/profiles.py) | 功率、风速、状态和共同风速箱 | 计算低出力片段、波动和机组间差异 |
| 07 · [src/scada/forecast.py](src/scada/forecast.py) · [src/scada/replay.py](src/scada/replay.py) · [src/scada/backtest.py](src/scada/backtest.py) | 截止时刻 T 之前的输入与分段规则 | 生成预测、冻结结果、揭晓实测和批量评分 |
| 08 · [src/scada/similarity.py](src/scada/similarity.py) · [src/scada/virtual_sensor.py](src/scada/virtual_sensor.py) | 历史曲线或独立测点 | 查找相似窗口、隔离历史续段、模拟目标测点缺失 |
| 09 · [src/evidence/repository.py](src/evidence/repository.py) · [src/scada/history.py](src/scada/history.py) | CSV、JSONL 和已有检测输出 | 对齐事件与机组，提供可追踪的历史证据 |
| 10 · [src/retrieval/hybrid_search.py](src/retrieval/hybrid_search.py) · [src/retrieval/evidence_gate.py](src/retrieval/evidence_gate.py) | 词法与向量候选、授权范围、证据摘要 | 合并检索排名，过滤无关或不属于本轮的证据 |
| 11 · [src/scada/review_report.py](src/scada/review_report.py) · [src/scada/hitl.py](src/scada/hitl.py) | 已核验结果、人工决定及审批版本 | 导出报告、保存中断检查点、恢复审批和创建工单 |
| 12 · [src/scada/storage.py](src/scada/storage.py) · [src/scada/events.py](src/scada/events.py) | SQLite 业务记录与事件游标 | 管理事务、保存状态和补发 SSE 消息 |

### 研究脚本与原有 Agent

| 研究方向 | 代码入口 |
|---|---|
| 离线分类、流式检测、提前预警 | [scripts/offline_detection/](scripts/offline_detection/) · [scripts/streaming_detection/](scripts/streaming_detection/) · [scripts/autoencoder_early_warning/](scripts/autoencoder_early_warning/) |
| 事件问答与工具执行 | [demo_agent.py](demo_agent.py) → [src/agent/llm_graph.py](src/agent/llm_graph.py) → [src/agent/executor.py](src/agent/executor.py) → [src/llm/answer_validator.py](src/llm/answer_validator.py) |
| 模型训练、消融与冻结复算 | [scada_tests/m8.py](scada_tests/m8.py) · [scada_tests/m8_replay.py](scada_tests/m8_replay.py) |
| 业务问题评测与安全测试 | [scada_tests/m9_eval.py](scada_tests/m9_eval.py) · [scada_tests/m9_safety.py](scada_tests/m9_safety.py) |
| 科研制图与统计口径 | [research_visualization/README.md](research_visualization/README.md) · [research_visualization/FIGURE_REPORT.md](research_visualization/FIGURE_REPORT.md) |

仓库另保留 [java-backend/](java-backend/) 中的 Spring Boot 工程。上述工作台使用 FastAPI 和 SQLite，运行主流程无需启动 Java 服务。

<a id="tests"></a>
## 测试与复现

在已准备好归档的环境中，可以先从原事件问答入口核对案例。下列命令使用本地 Mock 和 BM25，不发送真实模型请求。

```powershell
& $py -B .\demo_agent.py --event-id 58 --query "为什么需要人工复核？" --mode llm_agent --provider mock --report-mode structured --retrieval-mode bm25
```

统一验收脚本默认关闭付费调用。按需选择以下动作，使用与安装时相同的 Python 解释器。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_m6_m9.ps1 -Action Check -Python $py
```

| 替换 `-Action` 的值 | 执行内容 | 额外条件 |
|---|---|---|
| `Build` | Vue 类型检查与 Vite 生产构建 | 已安装前端依赖 |
| `Check` | 复核图、证据绑定、人工审批与隔离测试 | 本地 C 场数据和 Python 测试依赖 |
| `Browser` | 桌面和窄屏交互，使用独立临时业务库 | Edge、Playwright、前端构建和实验材料 |
| `Review` | C 场整场复核及明细复算 | 原始数据、关联检测档案和 PDF 字体 |
| `Replay` | 加载已保存的模型，核对逐点输出和指标 | 对应版本的 [机器学习依赖](requirements-m8.txt)、回测归档和检查点 |
| `Eval` / `Safety` | Agent 业务问题对照 / 异常与权限矩阵 | 完整本地分析材料 |

具备本地数据和实验归档的验收环境中，**423 项独立 Python 测试通过**，包括原有 416 项和复核流程 7 项。配置矩阵中的重复执行单独统计。仓库未附带完整实验环境，首次克隆建议先运行示例工作台。

### 延伸阅读

- [Web 安装与操作手册](REVIEW_WEB.md) · [Agent 运行手册](AGENT_RUNBOOK.md)
- [知识库与基础检索](PHASE2.md) · [混合检索](PHASE3.md) · [动态路由](PHASE35.md)
- [时序检索架构图](docs/m4_architecture.svg) · [机组对标与虚拟传感器](docs/m5.md)
- [数据审计报告](reports/CARE_v1_Wind_Farm_C/REPORT.md) · [验收用例定义](WIND_SCADA_ACCEPTANCE.json)

## 使用限制

- 风场间的时间轴和功率尺度可能经过匿名化处理。项目保留原始尺度，不使用日期拼接不同文件，也不据此估算收入或损失。
- 低出力、重构误差和告警是需要核查的线索。故障原因、维修动作及现场安全决策仍需额外证据和专业人员判断。
- 用户与会话隔离用于本机演示。正式部署还需要独立身份认证、角色权限与审计策略。不要将 API 密钥、原始数据或业务日志写入仓库。
