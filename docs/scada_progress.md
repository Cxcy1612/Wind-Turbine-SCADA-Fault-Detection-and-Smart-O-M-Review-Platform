# SCADA 运行复核台 · 阶段记录

## 2026-12-30　M5 机组对标与虚拟传感器

[实验报告](../reports/scada/20261230_203006_616304_m5/M5验收报告.html) · [验收 JSON](../reports/scada/20261230_203006_616304_m5/acceptance.json) · [测试与回归](../reports/scada/20261230_203006_616304_m5/regression.md) · [命令与限制](m5.md)

- M5.1 核验 95 份、36 台、5,242,948 条。B、C 场 73 份可比较归一功率、波动与振动，C 场 58 份可对照同单位温差。绝对功率排名 0 份。C-1 与 C-4 在状态 0 下有 45 个共同风速箱，逐箱相对 P50 差等权均值 −0.10153749，交换方向后符号反转。
- M5.2 三场分别选择机舱、轮毂和发电机冷却空气温度。全部文件完成四种遮挡。C 场一小时 MAE 前值 0.7902 °C、多变量 Ridge 3.6384 °C。24 小时分别为 5.1217 °C 和 3.7545 °C。B 场 24 小时仍以前值误差更小。A、B 场单位字符损坏，保留原温度尺度。事件 36 的 144 格实缺无估计和评分。
- 两工具沿用任务授权、SQLite、SSE、进程恢复、LangGraph 和 Evidence Gate。旧测试 402 项及新增 14 项通过，6 组 M5 验收通过，独立复算 370,928 条遮挡索引、2,010 组指标。原始文件指纹均与 M0 一致。未调用付费模型，未改三路历史检测和旧权重。后续宜先核实量纲并改善长缺口的经验区间覆盖。

## 2026-12-30　M4 相似历史检索与时序 RAG

[使用方法和接口](../REVIEW_WEB.md#similarity) · [运行页面](http://127.0.0.1:8765/?mode=similarity) · [离线综合报告](../reports/scada/20261230_164658_973192_m4/M4验收报告.html) · [四方法与 DTW 消融](../reports/scada/20261230_164658_973192_m4/RESULTS.md) · [M3 误差分解](../reports/scada/20261230_164658_973192_m4/M3误差分析.md) · [逐案观测](../reports/scada/20261230_164658_973192_m4/cases.json) · [代码及数据版本](../reports/scada/20261230_164658_973192_m4/versions.json)

在项目、下载包及本机常用文档目录未找到 WIND_SCADA_M3.md 与 WIND_SCADA_M4.md。按本轮用户任务、WIND_SCADA_CODEX 第 6 节、WIND_SCADA_ACCEPTANCE 的 M4-01 至 M4-03 和实际接口实施。M3 存档只读，原 95 份文件版本相同。未修改原数据与权重，未连接付费服务。

### 记录与证据

[模块图](m4_architecture.svg) · [调用时序](m4_sequence.svg) · [曲线叠加](../reports/scada/20261230_164658_973192_m4/desktop-overlay.png) · [后续一小时](../reports/scada/20261230_164658_973192_m4/desktop-follow.png) · [手机](../reports/scada/20261230_164658_973192_m4/mobile-follow.png) · [逐文件检索资格](../reports/scada/20261230_164658_973192_m4/eligibility.csv) · [浏览器导出](../reports/scada/20261230_164658_973192_m4/desktop-export.csv)

C 场 53 号机组 1.csv 的首次演示截至文件内部的 2026-09-30 00:00，6 小时双通道查询含 36 格。合格候选 1,220 段，冻结 5 段。第一名 W1 的起止标签为 2026-02-04 11:00 至 16:50，初排第 4，重排综合距离 0.6173。续段到 17:50 结束，最后一格功率为 0.47416。6 小时单通道、24 小时单通道与双通道分别有 1,221、339、336 段。时间标签不用于跨文件比较。

- 查询每格可选。候选从本文件首格按固定块取样，输入 36 或 144 格，另留 6 格，后续块在保留格后开始。缺行、冲突和无效输入使窗口不合格。冻结后对续段中真实缺测的格留空，不按结果补选。这可以隔离结局，代价是漏掉跨块形态。
- 原尺度统计量用合法历史候选的标准差缩放，12 段均值取自各窗口独立标准化的曲线。初排按形状 60%、统计 40% 取前 16。重排使用带宽 3 或 14 格的 DTW 替换形状项，保留统计权重。状态只用于说明差异。没有人工相似性标签，不以预测结果声称语义召回率。
- 检索主逻辑为 `src/scada/similarity.py`，`src/scada/curve_agent.py` 定义检索与解释的 LangGraph 分支。检索结果通过 `src/retrieval/evidence_gate.py` 的曲线校验。BM25 仅在审核通过的当前派生说明内执行。查询与证据编号按任务绑定，解释不直接输出故障判断。
- 复用 `src/scada/{jobs,worker,storage,service}.py`，新增 `src/review_web/similarity_api.py`，调整相邻的 app.py 和 jobs_api.py。前端新增 `frontend/src/scada/{Similarity.vue,CurvePlot.vue,similarity.css}`，更新 scada.ts、Workbench.vue、Replay.vue、data.ts、ToolDetails.vue 和 workbench.css。
- 验收入口为 `run_review_web.ps1 -Action Similarity`，依赖 `scada_tests/{test_similarity,m4_acceptance,m4_experiment,m4_report,m4_manifest}.py` 及 `frontend/tests/similarity.cjs`。复现时新建带时间戳的目录，禁止覆盖 M3。运行命令和回退见 REVIEW_WEB.md。

### 实验结论

完整 M3 逐点诊断使用 845,040 行。三个时距的 Ridge 中位误差更大，P95、P99 较小。10 分钟逐点胜 97,438、负 180,402、平 0。按基线误差最大的 5% 分组后，这组对总体 MSE 变化贡献 −0.002645，其余样本贡献 +0.001078。前者抵消了后者。因此更大的典型误差和更小的总体 RMSE 可以同时出现。平稳与高波动按过去 36 格功率标准差和各文件训练段四分位数分层。详细分布、逐点胜负和分机组数据见 [M3 误差表](../reports/scada/20261230_164658_973192_m4/m3_errors.csv)。

[抽样方案](../reports/scada/20261230_164658_973192_m4/policy.json) · [预测逐点](../reports/scada/20261230_164658_973192_m4/points.csv) · [冻结排名与耗时](../reports/scada/20261230_164658_973192_m4/queries.csv) · [按机组、风场、时距的指标](../reports/scada/20261230_164658_973192_m4/metrics.csv) · [按机组和风场的耗时](../reports/scada/20261230_164658_973192_m4/performance.csv) · [内存探针](../reports/scada/20261230_164658_973192_m4/memory.csv)

M4 预测对照使用 6 小时功率单通道，从每文件评估首格开始每 36 格抽取一次。7,896 个候选起点中有 7,854 个检索到片段。基线与 Ridge 逐点核对旧存档。四种方法在同一组有效目标上评分，各机组单列原始误差，跨机组按文件训练功率标准差缩放后合并有效点。此处与 M3 机组等权宏改善率的分母不同。

| 时距 | 四法配对 | 持久性 MAE | Ridge MAE | 初排 MAE | DTW MAE | DTW 相比初排改善 |
|---|---:|---:|---:|---:|---:|---:|
| 10 分钟 | 7,738 | 0.10662 | 0.11377 | 0.22911 | 0.21439 | +6.43% |
| 30 分钟 | 7,736 | 0.17760 | 0.19511 | 0.28130 | 0.26925 | +4.28% |
| 60 分钟 | 7,734 | 0.25178 | 0.27313 | 0.33447 | 0.32636 | +2.42% |

本页采用 20261230_164658_973192_m4 这轮结果。三时距一起计算，已加载投影后，单次初排均值 1.658 ms，重排全流程均值 3.906 ms，P95 分别 2.088 与 4.601 ms。两种检索在每文件首格单测中的额外跟踪分配峰值均为 1,601,272 字节。整进程 RSS 最大采样 197.6 MiB。与 [上一轮完整验收](../reports/scada/20261230_164153_112898_m4/RESULTS.md) 对比，逐点 CSV、指标 CSV/JSON、资格表、M3 误差表和违规计数逐字节一致。耗时和内存只报告本机实测，不承诺部署表现。

### 验收

| 项目 | 结果与实测 |
|---|---|
| M4-01 pass | 抽样初排与重排共检查 78,540 个返回项，自身、相交、未来越界、缺口各 0/78,540。四配置各 95 份首个可用评估格再查 3,800 个返回项，四类各 0/3,800。两种统计不去重，不将它们相加作为独立样本数。 |
| M4-02 pass | 两份隔离投影分别扰动 30 个历史续段格和 2,160 个查询后格，两次均未改变初排、重排、距离和区间。前者改变历史续段，后者未改变历史续段。 |
| M4-03 pass | 文件首个完整窗口实际可返回 0 段，助手解释历史不足。事件 36 缺口 144 格，跨缺口检索返回 0 段。 |
| API、浏览器、实验 pass | 跨身份拒绝 3/3，跨线程拒绝 6/6。旧任务拒绝、冻结摘要错误拒绝、续段幂等，任务取消、继续和恢复到新 run_id 均通过。Edge 1440×990 与 390×844 检查圈选、通道切换、问答、续段、证据定位、导出和刷新。 |

[验收清单](../reports/scada/20261230_164658_973192_m4/acceptance.json) 共 pass 6、fail 0、blocked 0、not_run 0。原任务书三项与补充三项分开编号。Python 原 394 项和新增 8 项共 402 项通过，0 失败、0 跳过。首次直接发现测试时缺包路径导致两个相对导入错误，补齐 `-t .` 后原 SCADA 76 项完整通过。重复运行不重计。旧验收记录如下。

- [M0/M1](../reports/scada/20261230_163743_566084/RESULTS.md) 16/16、[M2](../reports/scada/20261230_163859_004250_jobs/RESULTS.md) 6/6、[M3](../reports/scada/20261230_163732_005301_m3/RESULTS.md) 4/4。另跑 [SSE](../reports/scada/20261230_163453_612950_sse/PERFORMANCE.md)、[治理](../reports/scada/20261230_164102_419420_governance/RESULTS.md)。原 Python 分组为 17、43（含治理 32）、9 和 7。
- [旧 Web](../reports/scada/20261230_163904_507248_regression/Test.log) 21 项、[旧浏览器](../reports/scada/20261230_163904_507248_regression/Browser.log) 9 场景、[Agent/RAG](../reports/agent_acceptance/20261230_163124_174372_offline_local/RESULTS.md) 284+13 项，58 个原事件双模式 116/116 保持一致。前端类型检查与构建通过。
- [M4 单测](../reports/scada/20261230_164658_973192_m4/unittest.txt) · [真实浏览器](../reports/scada/20261230_164658_973192_m4/browser.json) · [故障注入](../reports/scada/20261230_164658_973192_m4/observations.json) · [安全检查计数](../reports/scada/20261230_164658_973192_m4/violations.json)。

三个时距上，DTW 比统计初排更准，均未超过持久性。建议仅作历史参照，先补充独立相似性标注，再预注册双通道与不同候选步长的对照，避免用本轮测试结果调参。尚不能据此判断 24 小时或双通道的预测收益、在线表现及新机组泛化。本轮止于 M4。

## 2026-12-30　M3 历史盲回放与短时功率预测

[打开本机报告](../reports/scada/20261230_160347_126675_m3/M3验收报告.html) · [逐项验收和实际样本](../reports/scada/20261230_160347_126675_m3/RESULTS.md) · [PowerShell、演示与回退方法](../REVIEW_WEB.md#forecast) · [文件清单与口径](../reports/scada/20261230_160347_126675_m3/eligibility.csv) · [模型](../reports/scada/20261230_160347_126675_m3/models.json) · [切分](../reports/scada/20261230_160347_126675_m3/splits.json) · [逐点 CSV](../reports/scada/20261230_160347_126675_m3/points.csv) · [独立复算](../reports/scada/20261230_160347_126675_m3/recomputed.json)

### 先看一条记录

C 场 53 号机组 1.csv（事件 1）符合条件。选择第一个可演示评估格 2026-09-30 00:00，最近 144 格完整。当前功率为 0.41712，Ridge 在 10、60 分钟的绝对误差较小，30 分钟较大。此例只演示操作。全量回测保留文件内评估段的全部时间格，未按有无未来值筛选起点。

[盲预测](../reports/scada/20261230_160347_126675_m3/desktop-blind.png) · [揭晓](../reports/scada/20261230_160347_126675_m3/desktop-reveal.png) · [手机](../reports/scada/20261230_160347_126675_m3/mobile-reveal.png) · [回退](../reports/scada/20261230_160347_126675_m3/desktop-rewind.png) · [事件 36](../reports/scada/20261230_160347_126675_m3/desktop-gap.png) · [批量](../reports/scada/20261230_160347_126675_m3/desktop-backtest.png) · [执行详情](../reports/scada/20261230_160347_126675_m3/desktop-tools.png)

### 范围与实现

- M0 目录逐一比对 95 份原始文件，版本差异 0。36 台机组，5,242,948 行。功率列为 A 场 22 份 `power_30_avg`、B 场 15 份 `power_62_avg`、C 场 58 份 `power_6_avg`。全部可做历史功率预测。A 场状态码仍未核实，M1 同风速分析仍限 B/C 的 73 份。保留观测零与有限负值，数据字典未定义特殊数值缺失码。原数据尺度不跨机组合并。
- 以文件内 10 分钟格完成时为可见时间。实际采集延迟及标签在区间的起止位置未知。若标签代表起点，决策墙钟还要后移一格。95 份均采用已有训练与预测边界，原训练段按时间留末 20% 只作独立诊断。每个时距单独限制训练及诊断的起点与标签。18 个输入仅用过去 144 格功率，含滞后、向后均值、标准差、差分。标准化只拟合训练段。本地解释器没有 sklearn，使用已有 NumPy 求解固定 α=1 的 Ridge，并用增广最小二乘复核。
- M2 文件作业负责拟合、诊断和批量滚动，模型按版本复用。历史回顾、盲回放、独立回测由服务端分线程授权。交互只读截至 T 的历史窗口及允许使用的模型，冻结和揭晓分别持久化。切换时间后旧编号失效。助手按本地意图读取同一份证据，不访问档案、通用检索或付费模型。旧科研入口、三路独立检测与原有状态保持。
- 新增核心 `src/scada/forecast.py`、`backtest.py`、`replay.py` 与 `src/review_web/forecast_api.py`。现有目录、调度、存储和服务适配位于 `src/scada/{catalog,jobs,worker,storage,service}.py` 和 `src/review_web/{app,jobs_api}.py`。
- 新增 `frontend/src/scada/{Replay.vue,ForecastChart.vue,forecast.ts,replay.css}`。入口与共享组件涉及 `frontend/src/scada.ts` 及 `frontend/src/scada/{Workbench.vue,ToolDetails.vue,data.ts,workbench.css}`。验收代码见 `scada_tests/{test_forecast,m3_acceptance,m3_batch,m3_recompute,m3_report}.py` 和 `frontend/tests/forecast.cjs`。同步更新 `requirements-review.txt`、`run_review_web.ps1`、`README.md`、`REVIEW_WEB.md` 和本页。

### 本轮验收

| 编号及结果 | 实测 | 可复查记录 |
|---|---|---|
| M3-01 pass | 在临时原始 CSV 遮蔽或扰动 T 后信号和标签，冷建与热读的输入、模型、校准、输出及解释摘要一致，揭晓值随副本改变 | [故障注入](../reports/scada/20261230_160347_126675_m3/observations.json) |
| M3-02 pass | 仅删 T+30，10 和 60 分钟不移位。事件 36 缺 144 格，缺口内拒绝，紧接缺口只提供基线。零功率有效，尾部无实测时不计误差 | [用例](../reports/scada/20261230_160347_126675_m3/unittest.txt) |
| M3-03 pass | 845,040 行逐点复算，网页核对 108 个机组时距组合。另对文件内 844,090 条目标时间与对应起点的持久性值及状态逐一核对，无错位。950 条目标超出文件 | [时间核对](../reports/scada/20261230_160347_126675_m3/cross-time-check.json) · [助手](../reports/scada/20261230_160347_126675_m3/assistant.json) |
| M3-04 pass | 副本反转档案后原预测不变。验证跨身份、跨线程、过期版本、重复揭晓、刷新、回退与导出边界。取消前完成 3 份，强退后保留 5 份，恢复接收 275 条事件，完成 95/95 | [浏览器](../reports/scada/20261230_160347_126675_m3/browser.json) · [重启](../reports/scada/20261230_160347_126675_m3/recovery.json) |

[M3 逐案清单](../reports/scada/20261230_160347_126675_m3/acceptance.json) 为 pass 4、fail 0、blocked 0、not_run 0。前端 vue-tsc 与 Vite 生产构建通过。Edge 1440 和 390 像素宽度的工作台交互通过。另核对离线 HTML 两种宽度，393 行、图片与相对下载链接完整。Python [改动前基线](../reports/scada/20261230_153829_547553_m3_baseline/) 387 项，改动后原 387 项与新增 7 项共 394 项通过，0 失败、0 跳过。下列复跑不重复计数。

- [M0/M1](../reports/scada/20261230_160345_945332/RESULTS.md) 16/16，[M2](../reports/scada/20261230_160506_266336_jobs/RESULTS.md) 6/6。[SSE](../reports/scada/20261230_160122_405452_sse/PERFORMANCE.md) 与[工具治理](../reports/scada/20261230_160708_716283_governance/RESULTS.md) 均复跑。计入 Python 的分别为 M0/M1 17、M2 43（含治理 32）、SSE 9。
- [旧 Web 测试](../reports/scada/20261230_160524_539750_regression/Test.log) 21 项，[浏览器](../reports/scada/20261230_160524_539750_regression/Browser.log) 9 个场景。[Agent 与 RAG](../reports/agent_acceptance/20261230_154746_288424_offline_local/RESULTS.md) 284+13 项，58 个历史事件双模式 116/116 原状态一致，另有 18 个离线检索联调用例。保留事件 58 的模型分歧、36 的缺口与 49 的未检出预警。

### 哪些机组受益

各时距均有 281,680 个候选，当前格缺 431 个，3,297 个只有持久性，另有 2,082 个当前格为有效零。先合并同机组多文件的有效误差，再对 36 台的无量纲 MAE 改善率等权平均，未排除机组。负值表示 Ridge 落后。详见[逐机组](../reports/scada/20261230_160347_126675_m3/assets.csv)、[风场](../reports/scada/20261230_160347_126675_m3/farms.csv)和[汇总](../reports/scada/20261230_160347_126675_m3/summary.json)。

| 时距 | 基线单独可评 | 成对有效 / 覆盖率 | MAE 宏改善 | RMSE 更低的机组及其样本 |
|---|---:|---:|---:|---|
| 10 分钟 | 281,120 | 277,840 / 98.64% | −6.92% | 除 C 场 43 号外的 35 台，264,172 格 |
| 30 分钟 | 280,904 | 277,637 / 98.56% | −7.65% | 全 36 台，277,637 格 |
| 60 分钟 | 280,596 | 277,336 / 98.46% | −7.51% | 全 36 台，277,336 格 |

按主指标 MAE，三个时距均为支持 0、持平 0、落后 36、证据不足 0。C-80 等少数文件改善，合并到相应机组后优势消失。若优先减少较大误差，RMSE 给出不同结论。滚动起点重叠，跨机组泛化、统计显著性与真实在线效果仍缺证据。本次止于 M3。

## 2026-12-30　M2.4 工具执行治理及 M2 全量回归

[打开本轮离线报告](../reports/scada/20261230_152310_258733_governance/M2.4验收报告.html) · [PowerShell、四张架构与时序图](../REVIEW_WEB.md#govern) · [逐项实测](../reports/scada/20261230_152310_258733_governance/RESULTS.md) · [新旧基准 JSON](../reports/scada/20261230_152310_258733_governance/comparison.json) · [M2 六项验收](../reports/scada/20261230_152128_382871_jobs/RESULTS.md) · [M0/M1](../reports/scada/20261230_152020_357887/RESULTS.md) · [SSE 对照](../reports/scada/20261230_151738_278093_sse/PERFORMANCE.md)

本节记录 M2.4 验收时的结论。下方 M2.3 和更早阶段记录保留当时的 not_run 标记。本轮按 `WIND_SCADA_ACCEPTANCE.json` 重新运行全部 M2 用例。未接入新数据、在线模型或新服务，未改动模型、融合、原始数据与历史实验。

### 入口审计与分工

| 入口 | 已有能力和发现 | 本轮行为 |
|---|---|---|
| 原 CLI 与 DeepSeek 分支 | Function Calling、授权、预算、Evidence Gate、报告再校验已有。同步返回后检查超时可能过迟 | 加入本轮控制器、队列起算、受剩余时间约束的网络超时与进程隔离。没有实发 DeepSeek 请求 |
| Mock 与规则图 | 有按参数缓存和两次无进展提前停止，但部分轨迹把停止写成完成，测点说明只根据已有描述判断进展 | 复用注册表和检查点。按有效证据集合计算增量，保留原低上限和工具错误回传配对，Mock 用量与实际计费分开 |
| 新 SCADA 复核助手 | 原来只回读选区，查询完成后才能看工具记录 | 确定性本地 LangGraph。核对选区、受控检查缺口两侧、验证、渲染。按需显示部分结果，支持 SSE 和主动取消 |
| 异步批任务 | 已有 SQLite 文件租约、缓存、调度与 SSE。取消只使旧结果失效，慢文件可能仍消耗工作槽 | 由线程监督最多三个独占计算进程，终止单个过期计算并归还额度。其他文件保留检查点。原 job_events 继续承担任务事件流 |

### 数据与安全边界

- 本机 95 份、36 台、5,242,948 条。B、C 场 73 份按数据版本、可比数和相对差距与两份历史基线逐一对照。A 场 22 份保留状态编码限制，不当作可比结果缓存。
- 事件 36 的采样窗口缺 144 格、24 小时。实测在首个缺口前后各一小时读取 6、6 个状态码为 0 的功率点。只说明两侧样本可用，缺口内无法判断停机。事件 58 按独立来源保留离线平均异常概率 19.38%、流式关联 0 段、ConvAE 提前 8.17 天。事件 49 未检出提前预警，不能据此确认正常。
- 复用 `tool_runs`，兼容旧库追加可空的 `detail` JSON。新增 `agent_runs` 只保存一次问答的运行头、归属、状态和受工具预算约束的脱敏事件列表。原 `job_events` 外键指向文件批任务，问答不会伪造批任务。事件写入与工具更新同事务，提交后通知。过期、已取消、已中断的运行不能写回会话指代。
- 登记同轮 `trace_id / task_id / run_id / tool_call_id`，日志不保存原始请求头、问题正文、思维过程或完整观测。CLI 用脱敏会话与 JSONL，Web 用脱敏引用和原 SQLite。工作台的本地身份仅适用于回环演示。运行实例独享工具权限范围、证据、熔断、预算和缓存，复用进程只提供容量和只读依赖。

### 文件清单

| 变更 | 项目根目录下的相对路径 |
|---|---|
| 新增执行治理及隔离 | `src/agent/governance.py`、`src/agent/isolation.py` |
| 原 Agent 与模型接口 | `src/agent/config.py`、`src/agent/turns.py`、`src/agent/graph.py`、`src/agent/llm_graph.py`、`src/agent/executor.py`、`src/agent/evidence_validator.py`、`src/agent/router.py`、`src/agent/report_generator.py`、`src/agent/tracing.py`、`src/llm/usage_tracker.py`、`src/llm/deepseek_client.py` |
| 新增补检、问答运行管理 | `src/scada/supplement.py`、`src/scada/runs.py` |
| 数据、调度与持久化 | `src/scada/service.py`、`src/scada/agent.py`、`src/scada/storage.py`、`src/scada/jobs.py`、`src/scada/worker.py`、`src/scada/events.py` |
| Web 接口与流复用 | 新增 `src/review_web/server.py`。修改 `src/review_web/__main__.py`、`src/review_web/app.py`、`src/review_web/scada_api.py`、`src/review_web/jobs_api.py`、`src/review_web/job_stream.py` |
| Vue | 新增 `frontend/src/scada/ToolDetails.vue`、`frontend/src/scada/agentStream.ts`。修改同目录的 `Assistant.vue`、`data.ts`、`jobStream.ts`、`JobCenter.vue` |
| 新增验收文件 | `scada_tests/test_governance.py`、`scada_tests/govern_fixture.py`、`scada_tests/m24_benchmark.py`、`scada_tests/m24_acceptance.py`、`frontend/tests/governance.cjs` |
| 复用验收、命令与说明 | `scada_tests/m2_acceptance.py`、`scada_tests/m2_restart.py`、`run_review_web.ps1`、`README.md`、`REVIEW_WEB.md`、`docs/scada_progress.md` |

清单按本轮开始时已有的工作区分类。部分目录在本轮之前已是 Git 未跟踪状态。前端生产构建位于 `frontend/dist`，实测产物保存在本机时间戳报告目录。

### 验收记录

| 任务书 | 结果 | 核查方式 |
|---|---|---|
| M2-01 | 通过 | 不同用户与线程并发，同线程按序，慢任务不阻塞其他会话 |
| M2-02 | 通过 | 任务、追问引用、运行事件与取消接口均检查所有权，错选区与跨事件被拒绝 |
| M2-03 | 通过 | 同参、参数排列、交替、周期、同知识改写均回放。补检按新测点和窗口实测增量通过，重复空缺口不二次计算 |
| M2-04 | 通过 | 阻塞桩进程身份、终止、槽位复用、异步清理、取消续算、迟到拒写、熔断与恢复 |
| M2-05 | 通过 | 批量强退重启、游标补发及问答强退重启。旧轮中断后拒绝写回，新轮重新读取证据 |
| M2-06 | 通过 | 文件、算法、参数与区间变化失效，无可用样本的历史限制不作为成功缓存 |

- [Agent 原有 284 项与知识库 13 项](../reports/agent_acceptance/20261230_150155_881291_offline_local/RESULTS.md)、[Web API 21 项](../reports/scada/20261230_152347_718218_regression/Test.log)、[M0/M1 的 17 项](../reports/scada/20261230_152020_357887/unittest.txt)、[批任务 11 项与治理 32 项](../reports/scada/20261230_152128_382871_jobs/unittest.txt)、[原有 SSE 9 项](../reports/scada/20261230_151738_278093_sse/unit.log)。合计原有 355 项与新增 32 项，共 387 项通过，0 失败、0 跳过。各套重复运行只计一次。
- [专项治理](../reports/scada/20261230_152310_258733_governance/unittest.txt)包括真实 PID 释放、故障隔离与证据约束。[原始观测](../reports/scada/20261230_152310_258733_governance/observations.json)中临时问答后端在第 7 条事件后强退，重启后补发中断状态。原运行返回被拒绝。新的归档和问答均通过校验。
- 58 个事件的 Legacy 与 Structured 各回放 58 次，原 Fusion 一致性 116/116。BM25、Hybrid、Hybrid Rerank 按两种协议和三个事件离线核对 18/18。仅用 Mock，无真实付费 API。
- Vue 类型检查与 Vite 生产构建通过。Edge 桌面 1440×990 与 390×844 移动视口实测。工作台 SSE 被真实中断后，前端用游标 7 重新订阅，完成三个工具。旧版 Web [9 个场景](../reports/scada/20261230_152347_718218_regression/Browser.log)另跑，不计入 Python 数量。

[桌面](../reports/scada/20261230_152310_258733_governance/desktop-details.png) · [移动视口](../reports/scada/20261230_152310_258733_governance/mobile-details.png) · [工具详情](../reports/scada/20261230_152310_258733_governance/desktop-tools.png) · [执行中](../reports/scada/20261230_152310_258733_governance/desktop-live.png) · [重连](../reports/scada/20261230_152310_258733_governance/desktop-reconnect.png) · [已取消](../reports/scada/20261230_152310_258733_governance/desktop-cancelled.png) · [批任务恢复](../reports/scada/20261230_151738_278093_sse/06-recovered.png)

### 退出与恢复验证

一次早期联跑已完成全部断言，但临时后端未在 60 秒内退出，整条命令失败。两次单独回放未复现，无法从当次日志确认唯一原因。已修复排队中的订阅可能延长关机等待的问题，统一生产与测试服务退出流程。专项测试在保持问答流打开时主动关闭后端，33.9 ms 内收到完整流结束，没有额外业务事件。完整 Stream 命令已重跑，退出码为 0。

### 批量 SSE 复测

相同的三进程配置，在独立 SQLite 上完成正常联网与断线恢复两组。每组轮询和 SSE 各 3 轮，共 12 × 73 份文件。沿用本地投影，业务结果缓存命中为 0，逐文件核对通过。在线组的轮次中位数从轮询的 27 次 HTTP、566.48 ms 进度显示 P50 变为 SSE 的 6 次 HTTP、20.19 ms。断线组的恢复耗时中位数为轮询 899.50 ms、SSE 44.00 ms。每轮 SSE 发送与收到的业务事件都是 222 条，漏发与重复为 0。另测了包含强退重启的一整批。用时和统计口径见上方 SSE 对照。

### 对照结论与限制

固定脚本三轮共 27 个实例。每版均有 102 次决策、66 次实算、36 次复用，重复或换词无增量的决策仍为 24 次。12 个循环样本两版都在预算内停止，正确记录无进展从 0/12 变为 12/12。合法三测点计划误拦 0/3，真实历史目标引用覆盖 27/27。五种故障恢复通过 5/5。不能将该组指标解释为线上 Agent 成功率、费用变化或模型准确率。

阻塞组限时 150 ms，平均返回 515.55 → 176.68 ms，平均超额 365.55 → 26.68 ms。隔离进程平均回收 3.479 ms。27 个实例的平均耗时 137.94 → 149.26 ms，P50 为 43.03 → 182.22 ms，P95 为 516.80 → 330.26 ms。峰值进程树工作集 95.88 → 127.29 MiB。Windows 进程重建、版本核查与序列化均有成本。样本有限，不能外推到生产并发。

受控补检目前只处理授权选区的首个缺口及一个指定信号，支持风速或功率。工作台为单机单服务，批任务可恢复，交互问答中断后要重新选择归档。熔断按运行隔离。长期占用 CPU 的内置计算采用独占进程，短目录/归属/版本检查在本进程同步执行，测试注入的本地闭包不提供进程强杀保证。网络链路按剩余时限设置超时，本轮未验证真实在线供应商。

M3 建议先落实截止时间和盲回放的隔离测试，再在相同有效起点比较 10、30、60 分钟持久性基线和对照模型，评分时报告可评估覆盖率。未进行 M3 开发。

## 2026-12-30　M2.3 任务进度、补发和恢复

[打开离线验收报告，内含 7 张截图](../reports/scada/20261230_100830_211670_sse/M2.3验收报告.html) · [交互说明、架构与断线时序图](../REVIEW_WEB.md#sse) · [浏览器实测](../reports/scada/20261230_100830_211670_sse/browser.json) · [逐轮性能报告](../reports/scada/20261230_100830_211670_sse/PERFORMANCE.md) · [M0/M1](../reports/scada/20261230_101036_249979/RESULTS.md) · [M2.1/M2.2](../reports/scada/20261230_101116_356771_jobs/RESULTS.md)

### 改动范围

本轮在 `main` 的已有工作区上增量修改。保留三路独立检测、原始数据及科研输出、旧版工作台、RAG 和 Agent。没有启用自动融合，没有调用在线付费模型。M2-03（工具循环与有效补检）和 M2-04（慢工具软超时等完整场景）继续记为 **not_run**。取消和迟到写入测试只覆盖本轮任务管理。

| 文件 | 变更 |
|---|---|
| 新增 `src/scada/events.py` | 业务事件、绝对计数、文件变化、线程安全通知、快照和 SSE 编码 |
| `src/scada/storage.py`、`src/scada/jobs.py` | 在原有事务内插入带载荷的记录，提交后唤醒。旧表只追加 nullable payload，不覆盖旧记录。每页重验归属，缺口切换完整快照 |
| 新增 `src/review_web/job_stream.py`，修改 `jobs_api.py`、`app.py` | 复用本机身份与线程校验，异步发送、空闲心跳、终态关闭、客户端中途退出主动释放 |
| 新增 `frontend/src/scada/jobStream.ts`，修改 `JobCenter.vue`、`Workbench.vue`、`jobs.css` | 按任务管理一个订阅，增量应用文件状态，异常时降级，页面和标签页恢复、日志与结果 |
| 新增 `scada_tests/test_stream.py`、`stream_fixture.py`、`m23_verify.py`、`stream_report.py`、`frontend/tests/stream.cjs` | 单元测试、独立服务、测试专用暂停和计量、真实 Edge 验收、基线及性能对照 |
| `scada_tests/m2_restart.py`、`m2_acceptance.py`、`frontend/tests/jobs.cjs`、`run_review_web.ps1` | 扩展 M2-05 为进程退出和 SSE 续接，适配刷新直达，新增 Stream 命令 |
| `README.md`、`REVIEW_WEB.md`、本页 | 入口、演示、操作步骤、验收方法与当前局限 |

### 故障和修复

初测在客户端刚收到一帧就断开时，偶尔仍有一名额外订阅者。响应体可能正停在异步生成器的 yield 之后，直接等待回收无法保证及时释放。增加 `JobStream.stream_response` 的 finally，显式关闭迭代器。新增中途发送失败测试，并通过浏览器复测订阅数。类型检查另发现主任务可部分完成、单个文件没有该状态，已拆分计数类型。

### 真实浏览器与文件验收

测试进程仅访问临时业务数据库，复用已有 SCADA 派生投影。受控暂停仅作用于隔离的文件计算入口，暂停期间未生成虚假进度。浏览器在本机 Edge 无界面模式下操作生产构建。真实文件 B 场 15 份及 C 场 58 份。A 场 22 份继续只展示可核实的数据，未纳入同风速功率对照。

| # | 操作 | 实测 |
|---|---|---|
| 1 | 提交 B、C 任务 | [实时进度、文件与日志](../reports/scada/20261230_100830_211670_sse/01-live.png)，可在结束前手动打开已完成结果 |
| 2 | 计算中刷新 | 回到同一线程与任务，完成 7 份，序号 26 |
| 3 | 浏览器离线再联网 | [离线](../reports/scada/20261230_100830_211670_sse/02-offline.png) 1321 ms 后[重新连上](../reports/scada/20261230_100830_211670_sse/03-reconnected.png)，36 ms 内从 7 份追至 19 份 |
| 4 | 关闭页面再打开 | 先验证订阅数为 0，使用同一浏览器身份显式恢复上次会话和任务 |
| 5 | [强制结束独立后端](../reports/scada/20261230_100830_211670_sse/05-restarting.png)并在同一端口启动 | [恢复提示](../reports/scada/20261230_100830_211670_sse/06-recovered.png)，保留 19 份。任务号不变，批次更新，序号从 62 前进至 67 |
| 6 | 从游标 1 重播 | 重新接收已见记录后仍为 7 份，序号仍为 26 |
| 7 | 游标超前及旧记录 | 浏览器 99999999 触发当前快照，单测另在私有数据库构造已清理的序号和旧表空载荷 |
| 8 | 两个浏览器上下文 | 两名用户各自订阅，探针同时看到 2 条连接 |
| 9 | 同身份另一线程、另一用户携带原线程或自己的线程 | 三次请求均在发流前返回 404 |
| 10 | 取消后工作进程返回、来回切换任务 | 实际拒绝 3 次迟到写入，刷新后原取消任务仍为序号 6、完成 0 |
| 11 | 继续已取消任务 | 同 task_id，新 run_id，重新建流，序号从 2 到 3 |
| 12 | 仅让流接口返回 503 | [任务快照降级](../reports/scada/20261230_100830_211670_sse/04-fallback.png)，约 2.1 秒观察到 2 次请求 |
| 13 | 恢复 SSE | 在不产生进度的受控暂停期，连续 2 秒内未再发出任务请求 |
| 14 | [终态与结果](../reports/scada/20261230_100830_211670_sse/07-complete.png) | 73 份自动加载，0 个订阅。服务仅保留调度器原有的一条空闲 WAL 连接，流不占用连接。浏览器无脚本错误 |
| 15 | 对比两份历史基线 | [恢复批次](../reports/scada/20261230_100830_211670_sse/functional-values.json)和 [12 个性能批次](../reports/scada/20261230_100830_211670_sse/performance-tasks.json)各 73 份均命中 0 条业务结果缓存，逐文件数据版本、可比样本数与出力差距完全一致 |

### 测试结果和测量口径

- [离线套件](../reports/agent_acceptance/20261230_094710_665990_offline_local/RESULTS.md) 284 项核心测试、13 项知识库测试，58 个事件的两种报告协议 116 次原判断一致，18 个专项检索均通过。真实模型 API 调用 0 次。
- [Web API](../reports/scada/20261230_101139_231197_regression/Test.log) 21 项，[M0/M1](../reports/scada/20261230_101036_249979/unittest.txt) 17 项，[M2.1/M2.2](../reports/scada/20261230_101116_356771_jobs/unittest.txt) 11 项，[新增 SSE](../reports/scada/20261230_100830_211670_sse/unit.log) 9 项。上述 Python 测试合计 355 项通过、0 失败、0 跳过，重复执行只计一次。
- M0/M1 验收 16/16。原始文件可读 95 份，36 台机组、5,242,948 行，58 个历史事件对齐，数据指纹 `7e6859a624a0`。M2 任务书 4 项通过、2 项未运行。复测 [M2-05](../reports/scada/20261230_101116_356771_jobs/restart.json) 在临时服务退出前接收 6 条、恢复后接收 221 条，227 个序号连续，已完成 1 份复用，剩余 72 份完成。此为独立的 HTTP 重启用例，与上表浏览器保持 19 份的运行分开计量。
- Vue 类型检查和 Vite 生产构建通过。[旧工作台](../reports/scada/20261230_101139_231197_regression/Browser.log) 9 项、M0/M1 和 M2.2 桌面与移动端均通过。主工作区已有 14 个已完成任务，重启前后数量不变。单进程调度器与 FastAPI 一起启动，首次运行在旧事件表新增可空列。

| 真实对照，三轮中位数 | 常连轮询 | 常连 SSE | 断网轮询 | 断网 SSE |
|---|---:|---:|---:|---:|
| HTTP 请求 / SSE 连接 | 18 / 0 | 6 / 1 | 15 / 0 | 7 / 2 |
| 带编号帧发送 / 收到 | 0 / 0 | 222 / 222 | 0 / 0 | 223 / 222 |
| HTTP 双向正文 B | 367530 | 248589 | 302396 | 249016 |
| 显示 P50 / P95 ms | 509.46 / 894.40 | 15.04 / 19.75 | 650.40 / 1891.43 | 17.54 / 985.51 |
| 首个非零进度 ms | 1041.00 | 378.60 | 1120.00 | 398.90 |
| 恢复联网至计数前进 ms | — | — | 924.40 | 30.80 |
| 接收序号遗漏 / 重复 | — | 0 / 0 | — | 0 / 0 |
| 进程树 CPU % / 峰值 RSS MiB | 179.51 / 369.19 | 161.23 / 359.35 | 166.97 / 399.04 | 169.34 / 403.87 |
| 任务总耗时 s | 4.79 | 5.30 | 5.02 | 5.44 |
| 提交至浏览器结果就绪 s | 5.21 | 5.66 | 5.78 | 5.92 |

每轮相同 3 个工作进程，交替运行两种模式。用同一后端重放原 850 ms 快照策略，保留原轮询的中途结果请求，SSE 默认只在结束时读取结果。双向正文字节未含协议头和 TCP 开销。客户端统计实际读取的带编号 SSE 帧，服务端统计交给 ASGI 的帧。断线瞬间可能多发送一帧，补发以客户端已接收游标为准。CPU 以单核 100% 计算，工作集叠加可能重复计算共享页。详细口径和单轮记录见[测量报告](../reports/scada/20261230_100830_211670_sse/PERFORMANCE.md)。

这次 SSE 明显改善了进度可见性并减少请求，未测得批处理耗时缩短。每种条件仅三轮、限本机回环，未模拟公网代理、跨机时钟和大规模客户端。当前实时订阅仅跟踪选中任务，其余任务选择时重新查快照。演示身份依赖本机 Cookie，关闭页面后仅可显式找回同一身份的上次任务。事件表随任务积累，尚无清理策略。

### 复现

在已有数据和依赖的仓库根目录执行。Stream 会依次运行新测试、隔离浏览器和对照实验、M0/M1 与原 M2 验收。业务库无需用于验收。旧版 9 项浏览器测试单独使用真实模式和显式示例服务，详见 [REVIEW_WEB.md](../REVIEW_WEB.md)。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_offline_validation.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Stream
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1
```

后续建议先明确慢工具超时与有效补检的验收口径，再决定事件归档期限和压力测试范围。本轮仅完成 M2.3。

## 2026-12-30　M2.1 多用户会话隔离、M2.2 异步任务与 SQLite

[启动与 PowerShell 请求说明](../REVIEW_WEB.md) · [运行复核台](http://127.0.0.1:8765/) · [原工作台](http://127.0.0.1:8765/legacy.html) · [用例结果](../reports/scada/20261230_093118_576966_jobs/RESULTS.md) · [数据库重启实测](../reports/scada/20261230_093118_576966_jobs/restart.json) · [性能对照](../reports/scada/20261230_093226_853787_perf/comparison.json)

代码基线为 `main` 分支 `92ee0c1` 及已有本机修改。上轮 M0、M1 的数据清单、验收结论和开发记录原样保留在下方。新一轮工作区指纹 `2ae2ca438125`，数据指纹 `7e6859a624a0`，完整输入与代码版本见 [versions.json](../reports/scada/20261230_093118_576966_jobs/versions.json)。所有实测产物均写入不同时间目录，Git 忽略的本机报告需单独留存。

### 改造前检查

- 原有 `Workspace` 共享目录、一个有容量上限的证据字典和编译图。M1 按客户端会话名匹配任务，仅进程内可用。原始文件扫描有锁，业务计算在扫描锁外。旧版问答的 `Sessions`、`Workflow.run`、`LLMWorkflow.run` 会把不同会话排进同一把锁。
- `LLMWorkflow` 在实例上存储用量、对话历史和调试预览。执行器已在每轮状态内缓存工具结果，键包含运行号、会话号和范围。原指代解析只复用确认过的实体，原追踪模块按运行写脱敏摘要。保留它们的预算、白名单、校验与降级策略。
- 变更前实际运行 17 项 M0/M1 Python 测试和 21 项 Web 测试，全部通过。改造前用 73 份真实 B、C 文件的默认评估段顺序调用 `Workspace.analysis`，总计 17.62 秒、4.14 份/秒，单次调用 P95 为 332.23 毫秒，进程峰值工作集 192.67 MiB。[基线明细](../reports/scada/20261230_005439_036201_M2_1_2/baseline.json)包含每份文件的数据版本、可比格数和差距。基线带图表采样，无批任务表或进程池，正式并发对照另用同一批处理入口。

### 运行边界与执行流程

1. 本机浏览器保存随机 HttpOnly、SameSite=Strict 的凭据。服务器计算 `user_id`，为新会话签发 `thread_id`，用两者核验所有任务操作。浏览器仅用 sessionStorage 定位本标签页的线程。不同浏览器配置文件模拟不同用户，“新会话”模拟同一身份的另一线程。当前没有登录、账户找回或正式身份认证。清除凭据或丢失线程号后不能只凭任务号恢复访问。
2. 同会话请求按进入顺序执行。公共锁只保护队列、短期目录快照和共享字典等必要区域。大模型跟踪器、草稿、协议历史与预览用每轮 ContextVar 保存。只有外部注入的有状态测试客户端额外串行。业务文件计算在锁外进行。只对当前任务、当前时间范围和数据版本仍一致的已验证引用解析“刚才这段”。旧版工具缓存仍限制在本轮。
3. 用户提交一个文件、多个文件、一个场站或多个场站。服务端检查参数和任务归属，规范化选择与时间。单一文件可指定时间范围和参照段，跨文件分别使用原文件的默认评估区间，不串接匿名时间轴。相同用户、线程和幂等键下，相同参数返回同一 `task_id`，不同参数返回 409。
4. 主任务拆成文件级检查点。全局最多 24 项活动任务、512 个待处理及执行中的文件，超过返回 429。调度器按最近派发时间在任务间轮转，有空位才送进池。最长按 1 秒兜底唤醒，正常提交立即唤醒。实测 8 个逻辑核，最大原始文件 354,063,087 字节，按 CPU 保留 2 核、可用内存留半及单文件预算设置 1 至 3 个工作进程，本机为 3。每个进程只读一份投影，调用原 `analysis.calculate`。
5. SQLite 写事务内校验主任务 `run_id` 和子任务领取令牌，提交结果索引、文件状态、工具执行记录和单调事件序号。状态按文件表汇总，避免重复累加。失败文件不会阻断同批其他文件。完成后可在任务中心点击复核，按同一文件与选区重新生成可追问的 M1 证据。A 场仍只保留状态原码，计算差距为空。
6. 取消使未完成令牌立即失效，已经运行的单文件允许收尾，旧返回不能写结果。重试只领取失败项。继续或重启会换运行编号，复核已完成项的依赖，仅计算未完成或已变更的文件。缓存键包含用户、线程、文件、机组、时间区间、参照段、数据版本、算法源码指纹、规则参数、工具及历史模式。只读源遵循现有文件身份与内容摘要机制，已变更项在重新计算前隐藏。盲回放截止点暂不开放，传入 `as_of` 会被拒绝。
7. 业务状态机从 queued 进入 running，终态为 completed、partial、failed 或 cancelled。变更时可提交 revision，过期返回 409。当前采用快照轮询，约 850 毫秒后发起下一轮，任务列表、详情和明细按同一版进度渲染。关闭页面不会触发取消。

### 存储与接口

本机数据库为 `.scada_cache/tasks-v1.sqlite3`，SQLAlchemy 管理连接。单工作区使用一个调度器，通过系统文件锁防止第二个服务抢占。SQLite 采用 WAL 和 NORMAL 同步，写事务使用 BEGIN IMMEDIATE。已验证后端进程突然退出后的恢复，未做断电试验。整机断电可能丢失最后一批未同步的提交。

| 表 | 主要内容与约束 |
|---|---|
| `agent_sessions` | thread_id 主键，绑定 user_id，仅存最近任务、已确认引用与轮次。原 LangGraph 检查点仍在内存中 |
| `jobs` | task_id 主键，用户、线程、幂等键联合唯一，参数摘要、运行代次、状态、时间、revision |
| `job_files` | 任务与文件联合主键，文件作用域、版本、尝试次数、领取令牌、排队与计算时间、结果指针 |
| `job_events` | 任务与递增序号联合主键，记录派发、成功、失败、失效、取消和恢复 |
| `analysis_results` | 结果主键，同线程同缓存键唯一，仅保存可复算的文件级摘要 |
| `tool_runs` | 每次调用独立编号，记录任务、运行、工具、文件、状态、缓存和耗时。不存原始 SCADA 行、问题正文或调试草稿 |

- POST `/api/threads` 建立或验证线程。后续任务请求使用同一浏览器 Cookie 与 `X-Thread-ID`。
- POST `/api/jobs` 返回 202。GET `/api/jobs`、`/api/jobs/{id}`、`/api/jobs/{id}/results` 分别读取近期列表、文件级进度和有效结果。
- POST `/api/jobs/{id}/cancel`、`/resume`、`/retry` 分别用于取消、继续和重试。原 `/api/scada/*` 与 `/api/chat` 保留，请求需保留身份 Cookie。
- 不把 LangGraph 会话检查点当作可恢复业务进度。旧版会话上下文和 M1 逐格交互底表仍为短期内存对象，进程重启后从任务摘要重新打开文件。业务表不产生真实工单或机组控制操作。

### 性能复算

以下为最终代码在项目盘使用两个独立 Python 进程分别执行 1 槽、3 槽的结果。每种配置在空业务库首次提交，再用新幂等键重跑一次。目录与 SCADA 投影已准备好。首次计算包含工作进程启动，重复批次校验依赖并复用结果。[串行](../reports/scada/20261230_093226_853787_perf/1-cold.json) · [三进程](../reports/scada/20261230_093226_853787_perf/3-cold.json) · [串行复用](../reports/scada/20261230_093226_853787_perf/1-repeat.json) · [三进程复用](../reports/scada/20261230_093226_853787_perf/3-repeat.json)

| 同一批 73 份文件 | 任务耗时 | 吞吐量，份/秒 | 平均排队 | 排队 P95 | 入队至完成 P95 | 纯计算 P95 | 采样峰值 RSS | 结果命中 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 槽首次 | 13.68 s | 5.34 | 7.32 s | 13.09 s | 13.21 s | 156.46 ms | 166.63 MiB | 0/73 |
| 3 槽首次 | 7.75 s | 9.42 | 3.94 s | 7.29 s | 7.54 s | 241.31 ms | 326.84 MiB | 0/73 |
| 1 槽复用 | 2.25 s | 32.42 | 1.13 s | 2.15 s | 2.17 s | 0 ms | 155.81 MiB | 73/73 |
| 3 槽复用 | 2.89 s | 25.22 | 1.44 s | 2.79 s | 2.81 s | 0 ms | 303.22 MiB | 73/73 |

首次三进程批次比单进程耗时减少 43.36%，吞吐量约为 1.77 倍。单文件纯计算 P95 与采样内存均上升，全部复用时多进程没有提速。四批的文件版本、可比格数、差距与 M1 基线逐项相同。文件时延从入队到完成，包含排队。P95 取向上取整后的排序值。峰值为约 50 毫秒间隔采样的父子进程 RSS 之和，可能重复计入共享页或漏掉短暂峰值。每种组合各运行一次，结果不能外推为线上容量。浏览器交互、故障注入与性能对照分别计时。

### 最终验收

- [M0/M1 回归](../reports/scada/20261230_093312_299218/RESULTS.md) 16/16，桌面及窄屏导出均复算到 −0.85465993%。数据覆盖仍为 95 份文件、36 台机组、5,242,948 行，B、C 共 73 份支持功率分析，C 场 58 份可对齐三路历史归档。
- [新增测试](../reports/scada/20261230_093118_576966_jobs/unittest.txt) 11/11。原有 Python 测试 335 项含核心 284、知识库 13、Web 21 和 M0/M1 测试 17，本轮合计 346 项通过、失败 0、跳过 0。验收用例不重复计入单元测试。[原 Agent 离线回归](../reports/agent_acceptance/20261230_092706_973625_offline_local/RESULTS.md)双模式 116/116 保留原始 Fusion，三种检索方式专项 18/18，真实模型请求 0。
- [本轮任务书验收](../reports/scada/20261230_093118_576966_jobs/acceptance.json) pass 4、fail 0、blocked 0、not_run 2。具体测试名与证据路径见机器可读结果及[运行观测](../reports/scada/20261230_093118_576966_jobs/observations.json)。
- M2-01 受控阻塞 C-1，同一用户第二线程 B-2 和独立用户 C-58 在释放前均完成。另在同一个 Mock 图实例交错调用三个事件，验证用量、调试预览、证据及队列等待。
- M2-02 跨用户和跨会话的任务、问答和导出访问均拒绝。连续指代核验成功，更换时间窗口后旧证据被拒绝。并发重复提交返回相同任务号，不同参数复用同键返回 409。
- M2-05 [临时服务实际强制退出](../reports/scada/20261230_093118_576966_jobs/restart.json)前保存 3 份文件，工作进程随父进程退出。新服务复用 3 份，继续 70 份，结果 73/73，失败 0。中断时在算的 3 份重新领取，152 条事件序号连续，重发请求仍为原任务号。
- M2-06 隔离副本中替换 C-1，仅 C-1 失效，B-2 保留。时间范围、阈值和算法指纹变化均未错误命中缓存。另测单文件失败重试、事务回滚、队列上限、取消恢复和 22 份 A 场无可比差距。
- M2-03 与 M2-04 完整场景未运行。未扩大工具循环与补检逻辑，也未提供在执行中强制终止单文件慢工具的硬时限。M2.3 的 SSE 和断线事件流补发、M2.4 的后续能力未实施。
- Vue 类型检查及双入口构建通过。Edge 旧版 9 项检查通过。新版桌面和窄屏已验证实际提交、取消、继续、刷新、复用、返回复核以及 A 场限制。[运行中](../reports/scada/20261230_093118_576966_jobs/desktop-running.png) · [完成](../reports/scada/20261230_093118_576966_jobs/desktop-complete.png) · [取消](../reports/scada/20261230_093118_576966_jobs/desktop-cancelled.png) · [复用](../reports/scada/20261230_093118_576966_jobs/desktop-reused.png) · [A 场限制](../reports/scada/20261230_093118_576966_jobs/desktop-restricted.png) · [窄屏](../reports/scada/20261230_093118_576966_jobs/mobile-complete.png)

### 文件与启动

| 路径 | 本轮改动 |
|---|---|
| `src/agent/turns.py`、`src/agent/graph.py`、`src/agent/llm_graph.py` | 队列、运行私有状态及排队计时 |
| `src/review_web/app.py`、`chat.py`、`scada_api.py`、`jobs_api.py` | 本地身份、会话归属、生命周期与任务接口 |
| `src/scada/service.py`、`agent.py`、`catalog.py` | 日志写保护、编译图初始化、依赖文件变更检查 |
| `src/scada/storage.py`、`jobs.py`、`worker.py`、`job_compute.py` | SQLite 业务库、状态机、进程池和单文件计算入口 |
| `frontend/src/scada/Workbench.vue`、`data.ts`、`JobCenter.vue`、`jobs.css` | 任务中心与原复核页联动、轮询和窄屏 |
| `frontend/tests/scada.cjs`、`jobs.cjs`、`scada_tests/test_jobs.py`、`m2_restart.py`、`m2_benchmark.py`、`m2_acceptance.py` | 新会话入口、故障注入、浏览器、进程重启与性能对照 |
| `requirements-review.txt`、`run_review_web.ps1`、`README.md`、`REVIEW_WEB.md`、本文 | 安装、启动、验收说明 |

本机项目专用 `.web_deps` 新增 SQLAlchemy 2.0.59、greenlet 3.5.6、psutil 7.2.2。Windows PowerShell 中执行下列命令。已安装且生产包存在时只需启动行。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Install
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1
```

在第二个项目终端使用 `-Action Test`、`-Action Scada`、`-Action Jobs`、`-Action Benchmark` 分别验证原 Web、M0/M1、本轮及性能，原 Agent 使用 `run_offline_validation.ps1`。原页面可通过 `/legacy.html` 访问。如需回退，停服务并保留业务库及 WAL，恢复部署前的 Web 代码与生产包。原始数据和实验无需恢复。下一阶段建议按任务书实现基于 job_events 序号的 SSE 订阅及断线续传。

## 上一轮 · M0 与 M1 阶段记录

2026-12-30，本机历史复盘。分支 `main`，开发前 HEAD 为 `92ee0c1`。本次验收代码指纹前缀为 `70a1414b6512`，数据指纹前缀为 `7e6859a624a0`。完整指纹与文件清单见[版本记录](../reports/scada/20261230_004253_547456/versions.json)。本文的报告链接指向本机独立生成的验收目录，未跟踪的本机产物不随 Git 分发。

## 现场与边界

- 开始时已有未提交的 `.gitignore`、`README.md`、`src/agent/config.py`、`src/agent/graph.py` 变更，以及尚未纳入 Git 的 Web、Java、平台入口、依赖、脚本、文档和测试等。保留这些文件，沿用原有 FastAPI、Vue、LangGraph、工具定义和历史归档。没有改动检测算法、权重、实验结果、旧 Agent 源码或原始 CSV。
- 开发前基线为 Web 21 项、知识库 13 项、核心 284 项，318 项全部通过。[基线报告](../reports/agent_acceptance/20261230_001626_579349_offline_local/RESULTS.md)记录原 Agent 的离线结果。
- 本轮只使用本地 CARE 文件、随附字典、审计表和可追溯实验输出。新页面采用本地规则及 LangGraph 只读工具，按会话、任务、数据版本和选区核验引用。原研究 CLI、RAG、Fusion 和完整 Agent 保留在各自入口。本轮未请求付费模型，未启用后续阶段。

## M0　实测范围

[审计摘要](../reports/scada/20261230_004253_547456/AUDIT.md) · [逐文件目录与字段口径](../reports/scada/20261230_004253_547456/catalog.json) · [逐文件及逐事件 HTTP 核验](../reports/scada/20261230_004253_547456/http_check.json)

| 场站 | 可读 / 扫描文件 | 机组 | 原始行数 | 可对齐三路归档 | 可做默认功率分析 | 具备预测输入条件 |
|---|---:|---:|---:|---:|---:|---:|
| C | 58/58 | 22 | 3,187,136 | 58/58 | 58/58 | 58/58 |
| B | 15/15 | 9 | 859,065 | 0/15 | 15/15 | 15/15 |
| A | 22/22 | 5 | 1,196,747 | 0/22 | 0/22 | 22/22 |
| 合计 | 95/95 | 36 | 5,242,948 | 58/95 | 73/95 | 95/95 |

三个目录中实际发现的 CSV 均已扫描。A 场缺少本地可独立核实的状态定义，仅展示原码、实测与质量信息。A、B 场缺少对应的三路历史归档。C 场每路独立可读 58 条，校验来源字节数、CRC32、行数、机组、事件及起止边界。时间轴只在核实过的单份文件内使用，不拼接匿名年份。各文件内部共 587 段断采，缺 30,924 格，重复和冲突均为 0。未知终点不外推。

预测输入检查只核实有训练段，并在评估段能找到连续的 144 格历史与 6 格后续功率。M1 未开放预测，实际执行 0 份，无预测精度结论。

## M1　操作、口径与复算

1. 打开[运行复核台](http://127.0.0.1:8765/)，选择 C 场、53 号机组、1.csv。时间区间含起点，不含终点。默认评估段有 2,161 格，状态 0 且风功率有效 2,121 格，可比 2,108 格，覆盖率 99.39%。其余为 13 格近零参照、15 格其他、19 格停机状态和 6 格服务状态。45 个有效分箱，差距 −0.93%，命中 6 个偏低片段。区间总体高于历史参照与局部偏低可以同时出现。
2. 同一文件更早训练段只取状态 0 且风功率有效的点。默认按 0.5 m/s 左闭右开分箱，至少 30 点，线性分位数计算 P10、P50 和 P90。历史分布带不表示故障概率。仅在 P50 大于 0.01 且总分母大于 0.01 时计算，功率保留原数据尺度。连续 6 格严格低于 P10 才标记，缺格、状态切换、无效值或无参照打断连续性。
3. 拖动功率时间带，点击偏低片段，再问“为什么把这段标出来？”。点击回答中的证据编号定位，点击“分析此段”才重算分母。切换文件会清空旧任务证据。切换到历史检测可分别核查离线、流式及提前预警。
4. 浏览器实测选区为 C-1 的 [2026-10-01 01:10, 2026-10-12 11:00)，1,643 格中有 1,628 格满足状态及信号条件，1,616 格可比，覆盖率 99.26%，命中 5 段。桌面及窄屏导出均复算得 −0.85465993%，页面显示 −0.85%。正值表示低于参照，负值表示高于参照。以下命令从仓库根目录复算桌面导出，预计得到 1616 与约 −0.85466。

```powershell
$dir = 'reports/scada/20261230_004253_547456'
$rows = @(Import-Csv "$dir/desktop-evidence.csv" | Where-Object { -not $_.reason })
$ref = 0.0
$diff = 0.0
foreach ($r in $rows) {
    $ref += [double]$r.reference
    $diff += [double]$r.reference - [double]$r.power
}
$rows.Count
if ($ref -gt 0.01) { 100 * $diff / $ref }
```

## 测试记录

本轮用例共 16 项，pass 16，fail 0，blocked 0，not_run 0。后续阶段不计入本轮分母。以下检查包含真实数据回归和临时隔离的边界测试，后者不进入页面。每项的完整测试名、证据位置和数值见[用例表](../reports/scada/20261230_004253_547456/RESULTS.md)、[机器可读结果](../reports/scada/20261230_004253_547456/acceptance.json)和[原始观测](../reports/scada/20261230_004253_547456/observations.json)。

| 用例 | 结果 | 核查内容及实测 |
|---|---|---|
| M0-01 | pass | 限制外部连接，扫描本地 95 份文件，独立读取三路归档。 |
| M0-02 | pass | 隔离目录分别验证仅原始文件、仅归档和空目录，可分析 1 份、可读 58 个事件、不可用。 |
| M0-03 | pass | 测试副本偏移 3 小时或校验值不符时禁止跨来源叠图。 |
| M0-04 | pass | 临时样本识别重复 1、冲突 1、缺行 3，反复读取不改变原文件。 |
| M0-05 | pass | A 场保留状态原码，缺字段的隔离样本 150 格标为未知。 |
| M1-01 | pass | 仅改动测试中的评价段，45 个参照分箱保持不变。 |
| M1-02 | pass | B-2 的 12 格限功率、C-1 的服务和停机状态被排除。 |
| M1-03 | pass | C-36 默认段 3,032 格，缺 144 格。单独选择缺口时差距为空。 |
| M1-04 | pass | 稀疏参照和近零分母均返回空值及原因。 |
| M1-05 | pass | C-1 与 B-2 默认差距分别约 −0.93% 和 +10.35%，符号与明细一致。 |
| M1-06 | pass | 5 格不触发，6 格触发，首末跨度 50 分钟，完整窗口覆盖 60 分钟。 |
| M1-07 | pass | 隔离聚合结果后离线、流式和 ConvAE 三路输出保持不变。 |
| M1-08 | pass | C 场事件 58 离线平均异常概率 19.38%，关联告警 0 段，最早提前 8.17 天，首段跨度 6 小时、7 个小时窗口。 |
| M1-09 | pass | C 场事件 36 在 2016-08-21 缺少连续 144 个十分钟点。仅据此无法确认停机。 |
| M1-10 | pass | C 场事件 49 回看 30 天未检出预警，提前量为空，不能推出设备健康。 |
| M1-11 | pass | 34,721 格预览抽样到 10,556 点，全量统计不变。桌面及窄屏完成联动、问答和导出复算。 |

- 修改后 Python 共 335 项通过，失败 0，跳过 0。原有 318 项，加上 [SCADA 17 项](../reports/scada/20261230_004253_547456/unittest.txt)，其中包含上表的 16 项及一项输入、会话和引用隔离测试。
- [原有离线验收](../reports/agent_acceptance/20261230_004202_024703_offline_local/RESULTS.md)中 Mock 两种报告模式各 58 项，Fusion 一致 116/116，三种检索模式专项 18/18。未据此评估真实大模型。
- Vue 类型检查和生产构建通过。旧版独立示例浏览器检查 9 项通过。[新版浏览器结果](../reports/scada/20261230_004253_547456/browser.json)记录 Edge 桌面 1440×950、窄屏 390×844 的实际操作。另经 HTTP 对 95 份文件和 58 个事件各发起一次问答，153 次均核验会话范围、数据范围和引用。全部选区的状态格数与排除项加可比格数均对上预期格数。
- [首页](../reports/scada/20261230_004253_547456/desktop-start.png) · [片段问答](../reports/scada/20261230_004253_547456/desktop-segment.png) · [缺口](../reports/scada/20261230_004253_547456/desktop-gap.png) · [独立检测](../reports/scada/20261230_004253_547456/desktop-history.png) · [窄屏](../reports/scada/20261230_004253_547456/mobile-linked.png)

## 修改与运行

| 路径 | 用途 |
|---|---|
| `src/scada/{__init__,readers,schema,quality,catalog}.py` | 分块读取、按来源缓存、状态及字段核验、时间质量、可用性清单 |
| `src/scada/{analysis,history,service,agent}.py` | 出力统计、独立历史卡、任务与导出、LangGraph 证据问答 |
| `src/review_web/{app,scada_api}.py` | 在原 FastAPI 服务挂载只读路由 |
| `frontend/index.html`、`frontend/legacy.html`、`frontend/vite.config.ts`、`frontend/src/scada.ts`、`frontend/src/scada/` | 双入口、工作台、图表、历史卡片、助手及样式 |
| `scada_tests/{__init__,test_scada,acceptance}.py`、`frontend/tests/{review,scada}.cjs` | 自动化断言、双入口浏览器验证与证据保存 |
| `run_review_web.ps1`、`.gitignore`、`README.md`、`REVIEW_WEB.md`、本文 | 启动、验收、缓存排除与交接 |

新增接口统一位于 `/api/scada`。GET 提供 `/datasets` 与 `/quality?dataset_id=C-1`。POST 提供 `/analysis`、`/history`、`/chat`、`/export/csv` 和 `/export/json`。客户端传文件标识和版本，后端按会话、任务校验，禁止传入任意本地路径。

本机 Python 3.12、Node.js 24、pnpm 11，沿用原有依赖。Windows PowerShell 中按以下命令启动。首次缺少依赖可将 Build 换成 Install。服务已启动时直接打开页面即可。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1
```

服务保持运行，在第二个项目终端执行以下命令。Scada 会创建新的验收目录。旧版示例的单独启动及 Browser 命令见[工作台说明](../REVIEW_WEB.md)。

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/api/scada/quality?dataset_id=C-1'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_offline_validation.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Scada
```

**回退与限制**　无数据库迁移，无新依赖。直接打开[原工作台](http://127.0.0.1:8765/legacy.html)可回到原流程。如需恢复旧首页，停止服务，将 `frontend/index.html` 的入口改回 `/src/main.ts`，在 `src/review_web/app.py` 取消挂载新增路由，重新构建并启动即可。无需回滚用户的其他文件。缓存和工具轨迹位于 `.scada_cache/`，验证产物在独立 `reports/scada/` 时间目录。当前任务在进程内有容量上限，重启或淘汰后需要重算。建议 M2 优先验证并发隔离、取消、超时和断线恢复，本轮未实现这些扩展。

## M6–M9　本地历史复核与模型实验 · 2026-12-31

[智能复核](http://127.0.0.1:8765/?mode=review) · [实验中心](http://127.0.0.1:8765/?mode=models) · [交付报告](../reports/scada/20261231_M6_M9_delivery/RESULTS.md) · [复现命令](../reports/scada/20261231_M6_M9_delivery/RUN.md) · [验收明细](../reports/scada/20261231_M6_M9_delivery/ACCEPTANCE.md)

在项目根目录执行 `powershell.exe -ExecutionPolicy Bypass -File .\run_m6_m9.ps1 -Action Start`。保持本地规则与 Skills 默认，复核报告只读历史数据，工单仅经人工确认后写入本机 SQLite。历史盲预测仍为独立会话。使用 Replay 读取冻结 M8 权重，不需要重复训练。

