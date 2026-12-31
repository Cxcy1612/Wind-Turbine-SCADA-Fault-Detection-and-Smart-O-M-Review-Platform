# 风电 SCADA 运行复核台

[默认首页](http://127.0.0.1:8765/)提供单文件功率与状态分析、三路独立历史检测、带引用的本地规则问答和明细下载。FastAPI 同时提供 Vue 生产页面和 API。服务仅监听回环地址，不对外检索，不调用付费模型，无工单或设备控制功能。

[原历史事件工作台](http://127.0.0.1:8765/legacy.html)独立保留原有 Fusion、Mock、BM25 与结构化报告。旧版演示和 CLI 仍可单独运行，原聚合结果不进入新页面。

## M5 同工况机组对标与虚拟传感器

首页选择[机组对标](http://127.0.0.1:8765/?mode=profiles)或[虚拟传感器](http://127.0.0.1:8765/?mode=virtual)。每个页面使用独立会话。前者按共同风速箱观察相对出力与连续一小时波动，后者通过四种遮挡比较中位数、短时前值和两组独立输入的 Ridge。点击问答下的证据编号定位数据，展开工具详情查看本次实测耗时。

[操作、接口、PowerShell 命令与复算说明](docs/m5.md) · [架构图](docs/m5_architecture.svg) · [调用时序](docs/m5_sequence.svg) · [本次实验与浏览器截图](reports/scada/20261230_203006_616304_m5/M5验收报告.html)。复验入口为 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Profiles`，需先构建 Vue。

## 从 VS Code 的 Windows PowerShell 启动

进入本仓库根目录。先安装独立 Python 依赖和前端依赖，再启动。首次安装需要下载缺失的依赖。已安装且未改前端时只需最后一行。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Install
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1
```

打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)，停止服务按 Ctrl+C。端口占用时可追加 `-Port 8770`，相应修改浏览器和请求地址。修改前端后执行 `-Action Build` 并刷新，修改 Python 或替换本地归档后重启。

- 本机验证环境为 Python 3.12、Node.js 24、pnpm 11。脚本优先使用本机 Codex 运行环境，缺失时依次尝试项目 .venv 与 PATH 上的 Python，前端使用本机 Node 和 pnpm.cmd。可以传入 `-Python .\.venv\Scripts\python.exe`。
- Python 依赖分为 [requirements-review.txt](requirements-review.txt) 与已有的 [requirements-agent.txt](requirements-agent.txt)，缺失时分别安装到 .web_deps 和 .agent_deps。Vue 生产包写入 frontend/dist。本轮基础分析无需向量模型。
- 首次加载按本地文件宽度和磁盘速度可能需要几分钟，等待目录扫描完成即可。导出的数据来自实际选区。未放置原始数据时可以单独查看历史检测，时序与归档均缺失时展示目录缺项。

<a id="similarity"></a>
## M4　相似历史检索与时序 RAG

[本机入口](http://127.0.0.1:8765/?mode=similarity) · [阶段进度、回归与结果](docs/scada_progress.md) · [架构图](docs/m4_architecture.svg) · [工具调用时序](docs/m4_sequence.svg)

### 从选区到证据

1. 在原工作台选“相似历史检索”。默认打开 C 场 53 号机组 1.csv。预览截至文件评估首格，可换文件和截止时间，预览最多 72 小时。拖动色块或下面的滑条选择 6 小时或 24 小时，核对起止标签。十分钟平均格以完成后可见处理。
2. 选择“仅功率”或“功率 + 风速”，点击“检索历史”。工作台在本机用独立线程接收任务快照和 SSE。只在同一文件的更早输入中查找。回到较早截止时重新执行检索，不复用旧选区的回答。历史预览属于独立复盘页面，和 M3 的盲回放会话分开。
3. 通过 W1 至 W5 选中一段，检查原始尺度、标准化形状、风速范围、状态码分布、缺失比例和初排与重排距离。数字越小表示方法定义下越近。A 场仅列出原码。查看无匹配示例时，把预览截止调到首个 6 小时窗口末格。C-1 本批次可用 2025-09-30 05:50。
4. 询问“历史上出现过类似走势吗？”“为什么认为这几段曲线相似？”“这些历史片段有哪些不同？”或“当时接下来一小时发生了什么？”。助手使用本地 LangGraph 与确定性规则，限定在当前任务，点击证据编号可定位。Q 为查询，W 为历史片段，D 为通过审核的派生说明，F 为已经发生的续段。打开扳手检查工具名称和耗时。没有续段实测的格留空，不能据此推断停机。
5. “导出 CSV”仅输出当前查询、冻结片段和已打开的历史续段。每格为 10 分钟。位置按窗口内第 1 格起算。功率保留原尺度，风速为 m/s。任务完成后刷新可找回同一身份、同一标签页当前任务的冻结结果。

### 运行与复验

已有依赖可直接使用。首次安装按本页的 Install 流程。本机 Python、Node、pnpm 与 Edge 的使用方式不变。生产页面和 API 由同一本机服务提供。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Start
```

在另一终端执行完整验收。需要保留本机 M0 投影、原始 CSV 及 M3 的 `reports/scada/20261230_160347_126675_m3/`。Similarity 在独立数据库中运行测试与浏览器，随后逐文件读原有数据，不写回原始文件。每次输出到新的 `reports/scada/*_m4/`。仅重跑数值部分时用同一个 Python 执行 `-B -m scada_tests.m4_experiment`。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Similarity
```

需要回归时顺序执行本页原有的 Stream、Govern、Forecast、Test、Browser 和 `run_offline_validation.ps1`。Browser 需另开示例端口。本机身份隔离不替代正式登录。回退前等待计算结束，停服并保留同版本工作区和完整的 `.scada_cache` 备份。使用对应旧版程序和旧库副本恢复，不让旧进程接管 M4 队列。

### 后端边界

![M4 架构](docs/m4_architecture.svg)

- `POST /api/similarity/session` 创建或取回专属线程，后续请求同时使用 HttpOnly 凭据与 `X-Thread-ID`。目录和预览使用 `GET /api/similarity/catalog`、`GET /api/similarity/preview`，服务端只接受已知数据编号和有效时间格。
- `POST /api/similarity/jobs` 接收 dataset_id、t、hours、channels、idempotency_key。前四项定义选区和方法，后者为 32 位十六进制幂等键。SSE、任务详情、取消、恢复、重试复用 `/api/jobs/{task_id}` 及其子路由。旧历史分析和盲回放线程不能读取本次曲线。
- `GET /api/similarity/{task_id}/result` 返回当前任务的 Q、W、冻结摘要和已授权的 F。`POST /api/similarity/{task_id}/ask` 仅接受 frozen 与 query。没有任意续段时间或路径参数。`GET /api/similarity/{task_id}/points` 导出同一对象。
- 仅追加 `similar_sessions` 与 `similar_followups` 两张 SQLite 表，前者绑定活动任务，后者按 task_id 和冻结摘要保存首次读取的续段。任务与排名复用 job_files、analysis_results、job_events 和 tool_runs。变更文件或算法后旧作用域被拒绝。未引入新微服务。
- M4 的 BM25 语料只有本轮已审核的曲线派生摘要，文本结果与曲线分开编号。旧故障结论、其他匿名时间轴和未经时间核实的文档不能进入相似性计算。旧 Agent、文本 RAG 和三路独立检测仍走原入口。

![M4 工具时序](docs/m4_sequence.svg)

<a id="forecast"></a>
## M3　从截止格预测到实际功率复算

[盲回放](http://127.0.0.1:8765/?mode=blind) · [批量回测](http://127.0.0.1:8765/?mode=evaluation) · [本轮离线报告](reports/scada/20261230_160347_126675_m3/M3验收报告.html) · [实测记录](reports/scada/20261230_160347_126675_m3/RESULTS.md) · [阶段进度](docs/scada_progress.md)

1. 在盲回放中选择 C 场 53 号机组 1.csv。等待文件准备结束，点“评估起点”，本批次 T 为文件内的 2026-09-30 00:00。左侧历史曲线截至 T，时间标签按采样格完成后可见处理，现场采集延迟未知。文件之间的匿名日期不可对齐。
2. 点击“预测未来一小时”，比较 P(T) 与 Ridge 的三个离散预测。展开助手下方的扳手，核对 `forecast_power`、版本、冻结编号和截止时刻。模型尚未就绪或 144 格不连续时，只用当前有效功率。当前格无效时请手动换点。所有数值保留原数据尺度，零功率是有效观测。
3. 点击“揭晓实测”。`reveal_forecast_actuals` 仅查询指定编号的三个目标格，找不到时保留预测并标出无法评分。再次揭晓沿用同一份评分。刷新仅恢复冻结值，前移十分钟后旧的揭晓与对话不可见。回到“历史回顾”才能访问历史检测与档案。
4. 在独立的批量回测页点击“运行全部合格文件”。页面沿用 M2 的 SSE、取消、继续计算和失败重试。完成后按文件、机组和时距切换，核对风场改善率，用“请助手复核评分”查看 `evaluate_forecasts` 的结果。逐点 CSV 含真值，仅在此模式导出。约 25 万 KB 的文件建议用脚本复算。浏览器与验收使用各自的身份和任务库，验收数据不会自动写进日常任务列表。

### 本机运行和复算

在仓库根目录运行。Python 端用已有 NumPy 实现 Ridge。浏览器复测需要本机 Edge 与 Playwright。若首次安装，按本页顶部的 Install 步骤准备环境。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Start
```

在另一个终端执行以下验收命令。Forecast 创建临时服务、独立 SQLite 和故障注入副本，用 M2 后台任务训练及回测。每次写入新的 `reports/scada/*_m3`，请为临时副本和逐点导出预留数 GB 空间。独立复算命令的示例路径指向本次产物，复测时换成最新目录。

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Forecast
$python = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
& $python -B -m scada_tests.m3_recompute '.\reports\scada\20261230_160347_126675_m3'
```

独立复算仅使用 Python 标准库。按时间、文件、时距重新检查持久性、预测与标签配对，再逐级核对 MAE、RMSE 与宏改善率。训练配置、切分、各文件权重和诊断见 `splits.json` 与 `models.json`。其余回归命令依次运行，避免重负载同时影响计时。Test 与 Browser 的原工作台环境按本页后文准备，Browser 另需在独立终端启动 `-Example -Port 8766`。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Stream
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Govern
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Browser
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_offline_validation.ps1
```

### 数据边界与持久化

- `POST /api/forecast/session` 为 blind 或 evaluation 建立独立线程。后续请求用本地 HttpOnly 身份与 `X-Thread-ID`。后端校验用户、线程、任务、文件、数据和算法版本。此隔离适用于本机演示，未实现正式登录。使用者可主动进入独立复盘查看历史，不适合用来约束能访问原文件的操作者。
- `POST /api/forecast/jobs` 交给 M2 执行。blind 指定 dataset_id 只准备单文件。evaluation 不指定文件时按清单执行全部合格文件。通过 `/api/jobs/{task_id}/events` 订阅进度。结果由 `job_files` 关联 `analysis_results`，执行详情沿用 `tool_runs`。
- 在 `/api/forecast` 下，`POST /window` 带 task_id、dataset_id、t 和 revision。服务端只返回至多 144 格历史。用最新 revision 调 `POST /freeze`，按返回的 forecast_id 查 `GET /records/{id}`。仅当用户确认，`POST /records/{id}/reveal` 才接受 confirm 为 true 与匹配的 revision。问答走该记录下的 `/ask`，只允许本地核对依据、预测和已揭晓误差。旧选区或越权查询被拒绝，版本变化要求新任务。完整汇总及导出仅对拥有对应回测任务的 evaluation 线程开放。
- 现有 SQLite 增量建表。`forecast_context` 保存模式、当前选区与修订号，`forecasts` 保存冻结记录和会话内唯一缓存键，`forecast_reveals` 以预测编号为主键追加评分，`forecast_batches` 保存批量冻结数组及分开的实测数组。功率投影按文件及方法版本独立缓存。更换版本前先等待任务结束、停止服务，备份整个 `.scada_cache`（含数据库和配套 WAL）。需要回退时，使用此前备份的程序和同版本库副本在独立目录启动，避免旧程序接管 M3 队列。

<a id="govern"></a>
## M2.4　复核助手的工具执行详情

在“历史检测”选 C 场事件 36，点击“补检缺口前后的功率采样”。展开回答下方“Agent 执行详情”，依次检查当前选区证据、缺口前一小时、缺口后一小时。扳手行显示真实函数、数据来源对应的时间窗、状态、耗时、缓存、重试和新增证据。展开页面下方“工具记录”可检查此前的目录、检测及出力工具。原工作台的离线 Mock 和 CLI 继续使用各自的报告协议。

- 事件 36 的缺失时段保留为空。补检取当前选区内首个缺口相邻的两段，最多各一小时，默认检查功率，提问明确写“风速”时检查风速。只纳入状态码已核实且为 0、相应测量有效的实际时间格。两侧给出独立计数，不能推断缺口内运行状态。没有有效状态定义时禁止补检该指标。
- 在选区内提问不会赋予跨事件、跨会话或任意文件读取权限。问答由本地规则、LangGraph 与已校验的本地结果生成。检索模型、在线生成及设备控制都没有接入这个新分支。
- 同一批次的任务编号不变，恢复时另发运行编号。问答每次提交也有独立运行编号。问答的运行号不能用作访问凭据。标签页持有的会话号要与本机 HttpOnly 身份匹配。已完成的分析、证据和提示均不进入 URL。
- 计时从 HTTP 入口或 CLI 调用开始。交互默认为 120 秒，工具默认 60 秒，受更短的剩余期限约束。批任务默认从子任务排队起计 1,800 秒，文件工具 60 秒。预算是上限，包含等待槽位的时间。取消要等待进程回收，限时不是实时操作系统的硬延迟保证。
- 默认 8 次工具、2 次补检、56 步，实际图还会预留报告与退出节点。工具控制层的剩余步数按工具执行及重试扣减，原 Agent 图另有节点级限制。缓存命中消耗决策和步骤，实际执行单独记数。模型保持调用硬上限 5 次，含失败与重试。LLM 的预算与模型用量沿用 UsageTracker，Mock 的估算只作限流。新工作台没有模型调用，记录 no_model。
- 每轮按工具累计故障，默认 3 次后熔断 10 秒，冷却后允许真实探测。若整轮已无进展则更早结束。临时网络错误只对可安全重试的只读操作退避，默认工具重试共 1 次，初始 40 ms 加减 20% 随机扰动，配置允许多次时按指数增加。权限、范围、缺数据和无效输出不自动重试。原生模型调用有独立的单次逻辑请求重试上限。参数拒绝按调用编号反馈，经新的授权检查后才可能继续。
- 状态以实际事件为准。部分回答会说明已取得的证据、缺失信息、停止原因、不能确定的结论和人工核查建议。没有可验证结果时直接返回错误。取消不会覆盖上一轮已确认的指代。

### 运行接口

沿用 `POST /api/threads` 及原先的历史或分析请求。问答可直接提交，也可以先申请运行编号来观察和取消。

| 方法与路径 | 行为 |
|---|---|
| `POST /api/scada/runs` | 用当前 session_id、task_id 申请一次性 run_id，须带 X-Thread-ID |
| `POST /api/scada/chat` | 原请求体可加 run_id。核对持有人与选区后只允许消费一次，线程内按序执行 |
| `GET /api/scada/runs/{run_id}/events` | 同源 Cookie 和 X-Thread-ID，Last-Event-ID 按本轮序号续传，游标失效补全快照 |
| `GET /api/scada/runs/{run_id}` | 只读脱敏的本轮事件，供 HTTP 与流终态先后到达时核对 |
| `POST /api/scada/runs/{run_id}/cancel` | 核对所有权，设置中止信号，等待对应工具退出。重做需新运行编号 |

事件流断开不会重复提交业务。取消问答或上游 POST 断开会传播到当前运行。批任务仍独立于浏览器连接继续执行。服务重启后批任务恢复未完成文件，问答保留已提交事件并将旧轮标为 interrupted。历史选区驻内存，需要重新选取，不能从旧运行猜测新的分析范围。

正常停止本机服务时，先唤醒并关闭已订阅的任务和问答流，通知仍在计算的问答停止，再由 FastAPI 清理调度线程和数据库连接。关闭订阅不写入假的完成事件。Uvicorn 等待在途 HTTP 请求的上限为 8 秒，进程与数据库的后续清理另计。强制结束进程则由下次启动检查未完成的运行。

### 工具治理架构

```mermaid
flowchart TD
  CLI["原 CLI · 规则 / Mock / 显式授权的 DeepSeek"] --> Legacy["原 LangGraph 与白名单"]
  Old["legacy.html · Mock"] --> Legacy
  Web["Vue · 复核助手"] --> Auth["本机 Cookie + 线程 + 选区"]
  Auth --> Local["SCADA LangGraph · 本地规则"]
  Batch["Vue · 任务中心"] --> Jobs["jobs 与 job_files · 文件租约"]
  Legacy --> Guard["运行级 Controller · 预算 / 指纹 / 取消 / 增量"]
  Local --> Guard
  Jobs --> Guard
  Guard --> Bound["可终止的本机计算槽"]
  Guard --> IO["短读取 / 带时限网络或异步操作"]
  Bound --> Verify["来源、版本、输出与证据校验"]
  IO --> Verify
  Verify --> Gate["旧图 Evidence Gate 与报告校验"]
  Verify --> Cards["SCADA 只读证据与三路独立检测"]
  Verify --> Store["SQLite · tool_runs / agent_runs / job_events"]
  Store --> Push["同源 SSE / 游标补发 / 终态快照"]
  Push --> Web
  Push --> Batch
  Guard --> Trace["本地脱敏 JSONL"]
```

### 调用及异常恢复时序

```mermaid
sequenceDiagram
  participant U as 工作台
  participant A as FastAPI
  participant G as 本轮控制器
  participant W as 工具工作进程
  participant D as SQLite
  U->>A: 申请 run_id，订阅 SSE，提交问答
  A->>D: 校验所有权与选区，原子领取
  A->>G: 带入口时钟入队
  G->>D: 登记等待、执行与指纹
  G->>W: 已批准参数与剩余时间
  alt 只读临时错误且仍有额度
    W-->>G: 受控错误码
    G->>G: 退避、检查预算与熔断
    G->>W: 有限重试
  end
  W-->>G: 结果或受控状态
  G->>G: 核对版本、范围与有效增量
  G->>D: 保存工具终态与进度
  D-->>U: 断线后从游标继续
  G-->>A: 通过校验的完整或部分证据
  A->>D: 确认运行仍有效，提交终态
  A-->>U: 经验证的回答或停止原因
```

### 循环识别

```mermaid
flowchart TD
  A["白名单、权限、参数与归属"] --> B{"剩余额度足够？"}
  B -- 否 --> X["停止并保留已验证部分"]
  B -- 是 --> C["扣决策额度，规范化参数与范围"]
  C --> D{"本轮有效缓存？"}
  D -- 是 --> E["复用并记一次决策"]
  D -- 否 --> F["执行与检查输出、数据版本及知识准入"]
  F --> G{"有新增获准证据？"}
  E --> G
  G -- 是 --> H["合并新增 ID、测点或有效时间格"]
  H --> I["校验证据是否充足"]
  G -- 否 --> J{"滑窗重复、周期、连续失败或无进展？"}
  J -- 是 --> X
  J -- 否 --> I
  I -- 还需有界补检 --> A
  I -- 足够 --> Y["按当前分支渲染并验证"]
```

滑窗默认 8，重复判断阈值 3，连续无证据增量 3 次。原规则图与 LLM 仍有更早的无进展停止条件，默认连续 2 次。三工具周期可能在第二圈尚未走完时已经终止。模型换词、证据重排、生成新日志编号都不会增加证据。受控补检按文件版本、测点和实测时间格去重，原窗口内已有点只计一次。重复的空缺口只保留失败标记，不进入成功缓存。

### 超时与取消传播

```mermaid
flowchart LR
  A["用户取消 / POST 断开 / 期限耗尽 / 租约失效"] --> B["运行取消信号或截止时间"]
  B --> C["阻止下一次调度和重试"]
  B --> D["异步任务取消并等待 finally"]
  B --> E["独占进程停止、join、关闭管道"]
  B --> F["网络连接与读取受剩余时间限制"]
  E --> G["只归还当前槽，保留其余任务"]
  C --> H["核对 run_id、状态与 worker_run"]
  D --> H
  F --> H
  G --> H
  H --> I["拒绝迟到提交，保留已完成检查点"]
```

### 本机复验

```powershell
Set-Location 'F:\u5712870\wind_farm_fault_detection'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Govern
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Stream
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_offline_validation.ps1
```

Govern 使用临时数据库、临时本机服务和无界面 Edge，独立运行基准、故障注入和移动视口检查。与编码前冻结的 `reports/scada/20261230_102519_651796_governance/bench.json` 对照。如缺少该档案，应恢复本机原记录，不能把当前值当旧基线。Stream 另行启动临时后端，执行批任务 SSE、73 文件对照以及 M0、M1、M2 六项验收。两条命令依次执行，避免性能样本互相干扰。旧 Web 的浏览器回归还需独立启动正常与合成示例服务，见本页原有说明。

## M2.1 至 M2.3 任务中心

打开首页后点顶部“任务中心”。在“按风场”选择 B、C 场，或在“按文件”勾选任意本地记录。“当前选区”沿用出力分析页的单一文件与时间段。跨文件任务使用各自默认评估段，按文件列出可比样本、覆盖率、出力差距与偏低段数。A 场只能查看原始状态及质量信息。单文件成功表示程序完成对照检查，能否计算差距仍由证据决定。

- 任务中心显示最近 50 项，选中的活动任务通过 SSE 实时更新。其他任务在选择或刷新列表时更新。点击“查看已完成结果”可提前检查文件，任务结束后自动加载结果。点击“复核”按文件和原区间重新生成本轮证据。
- 刷新当前标签页会重新进入原任务。关闭页面不取消计算。重新打开同源网址后，进入空会话的任务中心并点击“恢复上次任务”。切回原会话时服务端会再次检查 Cookie 与线程归属。
- “取消任务”阻止下一批派发，未完成项的旧写入会被拒绝。在算的文件允许收尾。“继续任务”恢复未完成文件和依赖有变化的文件。“重试失败项”仅处理失败项。累计耗时包含排队与暂停时间。命中缓存计入完成数，计算栏为 0 毫秒，读取与校验仍有耗时。
- 本地演示身份用 HttpOnly、SameSite=Strict 的浏览器 Cookie 标记，有效期 30 天。普通窗口和独立浏览器配置文件可演示不同用户。点“新会话”可在同一浏览器另开一个隔离线程。标签页的 sessionStorage 保存当前会话、所选页面、任务及游标。localStorage 按本地身份保存上次任务的线程号、任务号和游标，便于显式返回。两者均不保存 Cookie 或分析结果。清除 Cookie 或丢失线程号会失去原入口的访问能力。本机未提供账户登录、权限分级或身份找回，不要将服务暴露到公网。
- 业务数据库位于 `.scada_cache/tasks-v1.sqlite3`。不要把整个 `.scada_cache` 当作可随意清空的投影缓存。需要备份时先停止服务，再保存该目录下的数据库及其同名 WAL 文件。只允许一个调度服务实例打开同一工作区。原有示例模式不会挂载任务接口。
- 更完整的持久化、并发策略和已验证限制见[阶段记录](docs/scada_progress.md)。程序没有联网采集、模型付费调用或机组控制操作。

<a id="sse"></a>
### SSE 实时通信与恢复

沿用同源 HttpOnly Cookie 和 `X-Thread-ID`。原生 EventSource 不能设置自定义请求头，Vue 使用 fetch 读取 UTF-8 事件流。服务端在发送 200 前核验身份和任务，越权请求返回 404。演示身份只适用于本机。

```mermaid
flowchart LR
    W[文件进程池] --> R[原调度器与 JobStore]
    R -->|同一事务| D[(SQLite 任务 / 文件 / 结果 / 事件)]
    R -->|提交后唤醒| N[每位订阅者一个异步信号]
    N --> S[FastAPI SSE]
    S -->|线程池短读 每页最多 64 条| D
    S -->|有序事件或权威快照| V[Vue 任务中心]
    V -->|断开时回退| H[原任务快照接口]
    H --> D
```

`GET /api/jobs/{task_id}/events` 接受可选的 `Last-Event-ID`，缺省从 0 开始。SSE 的 `id` 是本任务的 `job_events.seq`，等于当次 `jobs.revision`。同一任务继续、重试或重启接管时换 `run_id`，序号连续。客户端丢弃其他任务、旧订阅和不高于当前版本的事件。累计数字取自数据库绝对计数，缓存命中已包含在完成数里。进度按成功和失败总数除以文件数计算，取消不会伪造 100%。

| 时机 | 事件名 |
|---|---|
| 建立与执行 | task_created、task_started、file_started |
| 单文件结果与进度 | file_completed、file_cached、file_failed、progress |
| 继续和恢复 | task_resumed、task_retried、task_recovered、file_invalidated |
| 终态 | task_cancelled、task_partial、task_failed、task_completed |
| 连接维护 | snapshot 使用当前版本，heartbeat 只含时间、任务、游标和保活说明，不分配业务编号 |

```mermaid
sequenceDiagram
    participant V as 浏览器
    participant S as FastAPI
    participant D as SQLite
    participant W as 文件调度器
    V->>S: Cookie、线程号、任务号和最后消费的序号
    S->>D: 校验归属
    S->>S: 登记订阅，先清信号再取页
    S->>D: 同一短事务读取头版本和下一页
    alt 游标异常、序列有缺口或旧记录无载荷
        S-->>V: snapshot 和当前 revision
    else 正常
        S-->>V: 按序逐条补发，直到追上头版本
    end
    W->>D: 提交文件结果、进度和新事件
    W-->>S: 提交后通知
    S-->>V: 按相同游标逻辑读取并推送
    V-xS: 页面关闭或断网，释放订阅
    W->>D: 继续计算，记录检查点
    opt 后端被终止后重启
        W->>D: 保留有效完成项，写入新 run_id 和恢复事件
    end
    V->>S: 携带 Last-Event-ID 重连
    S-->>V: 补发遗漏事件，终态发完关闭连接
    V->>S: 查询最终快照和结果
```

空闲 10 秒一次心跳。在等待、网络发送和浏览器读取期间不持有数据库事务。浏览器在建流超时、流中断或连续 24 秒无数据时重新连接。网络在线且流异常时，约每 850 ms 读取一次详情，按退避间隔重建流。浏览器报告离线时停止请求并等待网络恢复。成功建流后停止降级读取。可用 [轮询对照入口](http://127.0.0.1:8765/?progress=poll) 复测旧频率。

### PowerShell 请求示例

在同一 PowerShell 窗口保留 `$scadaWeb` 和 `$headers`。示例从当前目录清单选择 B 和 C 两个场站，不在请求里传用户号、文件路径或任何测量值。

```powershell
$base = 'http://127.0.0.1:8765/api'
$thread = Invoke-RestMethod "$base/threads" -Method Post -SessionVariable scadaWeb
$headers = @{ 'X-Thread-ID' = $thread.thread_id }
$payload = @{ idempotency_key = [guid]::NewGuid().ToString('N'); farms = @('B','C') } | ConvertTo-Json
$job = Invoke-RestMethod "$base/jobs" -Method Post -Headers $headers -WebSession $scadaWeb -ContentType 'application/json' -Body $payload
$url = "$base/jobs/$($job.task_id)"
Invoke-RestMethod $url -Headers $headers -WebSession $scadaWeb
# 读取完整回放，命令在终态返回。把 0 换成已收到的业务 id 可验证补发。
$streamHeaders = @{ 'X-Thread-ID' = $thread.thread_id; 'Last-Event-ID' = '0'; Accept = 'text/event-stream' }
(Invoke-WebRequest "$url/events" -UseBasicParsing -Headers $streamHeaders -WebSession $scadaWeb).Content
Invoke-RestMethod "$url/results" -Headers $headers -WebSession $scadaWeb
```

同一提交发生网络重试时复用原 `$payload`。要发起新的计算，生成新的幂等键。按任务状态选择以下操作，不能对已完成的任务执行取消。

```powershell
# 仅在排队或执行期间取消
Invoke-RestMethod "$url/cancel" -Method Post -Headers $headers -WebSession $scadaWeb
# 继续已取消的任务
Invoke-RestMethod "$url/resume" -Method Post -Headers $headers -WebSession $scadaWeb
# 仅在有失败文件时使用
Invoke-RestMethod "$url/retry" -Method Post -Headers $headers -WebSession $scadaWeb
```

### 验收与测量

推荐先构建，再执行 Stream。该命令自行启动临时服务、独立数据库和无界面 Edge，先做 SSE 专项、强退重启和 12 轮性能测量，随后在临时服务重跑 M0、M1 和 M2-01 至 M2-06 全部用例。仅终止测试创建的进程。运行期间不要并行启动其他重负载实验。需要本地 73 份可分析文件、既有投影和 `scada_tests/m23_verify.py` 中列出的两份历史结果存档。缺失存档时会报错退出。每轮输出独立的 `reports/scada/*_sse/` 目录，保留浏览器截图、原始观测和 PERFORMANCE.md。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Stream
```

以下为原 M2.2 入口。Jobs 的浏览器部分使用指定端口的运行服务，会提交临时身份的真实任务。需要与业务库隔离时用上面的 Stream。Benchmark 是原文件并发基准。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Jobs
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Benchmark
```

## 新版首页演示

1. 选择 C 场、53 号机组、1.csv。默认选择原文件的评估段。点击右上角“本地数据”核对三场可用性。时间以匿名原始时间为准，区间含起点、不含终点。
2. 拖动功率时间带选择新范围，或者填写起止时间后应用。可点击“还原”回到默认评估段。橙点表示低于同箱 P10，连续达到阈值的区间在时间图上以浅橙色标出。缺行区间断线。
3. 点击下方偏低片段定位，查看高亮点，再问“为什么把这段标出来？”。定位保留全选区分母，点击“分析此段”才切换统计范围。点击助手的证据编号回到图表或明细。工具记录可查看实际函数、样本、耗时、来源和缓存状态。
4. 点击“导出明细”和“证据摘要”。逐格 CSV 中 reason 为空的行是可比行，取这些行的 reference 和 power 按 100 × Σ(reference − power) / Σreference 复核。示例命令与结果见[阶段记录](docs/scada_progress.md)。
5. 选择 36.csv 核对断采，选择 58.csv 后切到“历史检测”，分别查看离线 V2、流式 V5 与 ConvAE。切换到事件 49，检查未检出预警与空提前量。仅在时间轴验证通过时允许绑定原始文件，缺项只影响对应能力。

另开终端运行 M0 / M1 验收。保持首页服务运行，浏览器测试依赖本机 Edge 和 Playwright。每次在 reports/scada 下建立独立时间戳目录。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Scada
```

## 原历史事件工作台与兼容接口

以下内容仅针对 [legacy.html](http://127.0.0.1:8765/legacy.html)，旧页面默认使用真实本地归档和离线 Mock 推理，当前归档只有 C 风场。
- 真实模式依赖 [Repository 的 FILES 与 EVENT_FILES](src/evidence/repository.py) 对应的本地实验归档。间断审计取自 reports/CARE_v1_Wind_Farm_C/time_gaps.csv。知识问答使用本地 knowledge_base。原始 SCADA、模型权重及批量重训均不参与 Web 启动。
- 缺失必需归档或检测结果不一致时返回 503。单个事件的从属文件在打开详情时校验，缺少间断表会单独提示。恢复文件后重启以刷新进程内的审计缓存。健康检查校验目录和 Fusion 索引，逐条检查请运行下文的接口测试。

### 没有实验归档时

需在启动命令中主动选择合成示例。可在第二个 PowerShell 窗口单独启动，示例页使用醒目标识，数据与真实归档隔离。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Example -Port 8766
```

[示例页](http://127.0.0.1:8766/)使用 9001 至 9004 四个虚构事件，覆盖有冲突、正常、无提前预警、存在间断和资料缺失的情形。回答由本地示例规则生成，不执行真实 Agent，校验状态和本轮人工复核建议均为 null。仅使用示例时首次安装也可附加 `-Example` 跳过 Agent 依赖。运行完整测试请使用默认安装命令。

## 浏览器演示

1. 点击顶部“待复核且无冲突”查看交集，与“模型冲突”对比。顶部数字始终是完整归档汇总，左栏显示筛选命中总数。筛选项取交集，选择新案例前先点“重置”。
2. 搜索事件 58，核对机组编号、三路判断与 Fusion 原判。点击“证据溯源”查看参考时刻、重构误差排名和采样间断。点击“重构误差能确认设备故障吗？”并展开阅读报告中的 E 和 K 引用，接着输入“这个传感器是什么意思？”。
3. 改搜事件 36，原对话清空。点击“数据间断能证明停机吗？”核对依据不足提示。Fusion 原判和 Agent 本轮复核建议分别展示。
4. 切到事件 49，点击“查看提前预警”。未检出预警没有提前天数，也不能单独证明设备正常。
5. 快速切回其他事件。列表、详情和问答的旧请求会被取消，即使延迟到达，也不会覆盖新事件。

## PowerShell 请求示例

在服务运行时，用另一个终端执行。请求正文显式转为 UTF-8 以兼容 Windows PowerShell。

```powershell
$base = 'http://127.0.0.1:8765'
(Invoke-RestMethod "$base/api/health").summary
(Invoke-RestMethod "$base/api/events?fusion_status=review_required&model_conflict=false&page_size=100").items.event_id
(Invoke-RestMethod "$base/api/events/58").reason
$body = @{event_id=58; query='为什么需要人工复核？'; session_id='demo-A'} | ConvertTo-Json -Compress
$r = Invoke-RestMethod "$base/api/chat" -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
$r | Select-Object event_id, asset_id, validation_passed, requires_human_review
$r.answer
```

| 接口 | 约定 |
| --- | --- |
| GET /api/health | 返回来源、推理模式、可用风场与机组、全局汇总。 |
| GET /api/events | 可组合 farm_id、asset_id、event_id、fusion_status、model_conflict、page、page_size。状态为 review_required、anomaly 或 normal。冲突传 true、false 或省略。页号从 1 开始，每页 1 至 100 条。无命中返回空数组。 |
| GET /api/events/{event_id} | 事件编号与机组编号独立。概率按 0 至 1 返回，页面换算为百分比。关联段数包含归档缓冲区。提前天数以分析窗口起点为参考。无预警返回 false，证据缺失返回 null。 |
| POST /api/chat | 只接受 event_id、query、session_id。编号为正整数或等价的十进制字符串。问题限 1 至 1800 个字符。会话标识限 1 至 96 个字母、数字、短横线或下划线。每个浏览器会话请使用独立随机标识。 |

无此事件或风场返回 404。非法编号、跨事件提问、越权参数、指代不清等返回 422。真实模式无法获得通过校验的最终报告时返回 503，前端不展示草稿、内部路径、会话状态或工具原文。

## 实现和判读口径

- [catalog.py](src/review_web/catalog.py) 每次列表请求用一份 Repository 读取 Fusion 索引，复用 with_model 的冲突口径。待复核取原始 integrated_final_status，模型冲突由 three_source_relationship 判定。二者独立统计。汇总和清单不执行模型或读取整批测点。
- 详情逐项读取离线 V2、流式 V5、ConvAE、原融合记录和审计表。依据已知融合关系给出中文说明，缺少说明会标记依据不足。时间间断仅保留分析窗口结束前已可见的记录。间断不能证明停机，重构误差不能单独确认设备故障。
- [chat.py](src/review_web/chat.py) 直接使用 build_workflow 和 run，固定 llm_agent、mock、structured、bm25。保留工具白名单、Evidence Gate、知识引用、原有预算和校验。输出只包含最终校验报告、来源标识、引用、证据状态和本轮复核建议。E 表示检测或审计证据，K 对应本轮通过检查的知识片段。问题涉及的证据不同，本轮建议也可能变化，Fusion 原判不随之改变。
- 单进程内串行调用图，最多保留 64 个活跃会话。换事件即重置当前会话的图检查点，重启会清空全部会话。Web 显式传入 log_dir=None，CLI 保留默认脱敏轨迹。无账户和多机共享能力，只用于本机历史回放。

## 验证

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build
# 先在两个终端分别启动 8765 真实归档和 8766 合成示例
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Browser
# 原有手册验收需要本地归档、RAG 依赖、向量与重排模型缓存
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_offline_validation.ps1
```

- [Web 接口测试](web_tests/test_review_web.py) 使用真实归档对照已有逐事件报告，分别检查合成示例、空目录和异常请求。缺少本地 Fusion 主表会跳过真实测试，不能据此宣称真实数据通过。
- [浏览器检查](frontend/tests/review.cjs) 使用本机 Edge 和 Playwright，覆盖桌面、窄屏、筛选、快速切换、请求失败重试和独立示例。缺归档页面由浏览器拦截模拟，API 缺归档测试另用空临时目录。当前机器使用预装 Playwright 1.62.1。没有预装时可在 frontend 目录用 pnpm 安装 Playwright 作为测试依赖。可用 REVIEW_EXAMPLE_URL 修改示例地址。
- 既有离线验收按 [AGENT_RUNBOOK.md](AGENT_RUNBOOK.md) 执行，生成独立时间戳目录。所有 Mock 结果仅说明本地流程表现，不能推断线上接口成功率。

## M6–M9　本地历史复核与模型实验 · 2026-12-31

[智能复核](http://127.0.0.1:8765/?mode=review) · [实验中心](http://127.0.0.1:8765/?mode=models) · [交付报告](reports/scada/20261231_M6_M9_delivery/RESULTS.md) · [复现命令](reports/scada/20261231_M6_M9_delivery/RUN.md) · [验收明细](reports/scada/20261231_M6_M9_delivery/ACCEPTANCE.md)

在项目根目录执行 `powershell.exe -ExecutionPolicy Bypass -File .\run_m6_m9.ps1 -Action Start`。保持本地规则与 Skills 默认，复核报告只读历史数据，工单仅经人工确认后写入本机 SQLite。历史盲预测仍为独立会话。使用 Replay 读取冻结 M8 权重，不需要重复训练。

复核 API 统一以 /api/review 为前缀，POST session 建立独立线程，其余请求携带同源 Cookie 和 X-Thread-ID。POST jobs 返回任务及计划，在 /api/jobs/{id}/events 订阅。GET reports/{task} 及其 /html、/pdf、/csv 获取报告。POST draft、orders/{id}/decision、orders/{id}/archive 仅通过显式人工操作，GET orders 和 orders/{id} 查询，GET models 读取冻结结果。服务仅限回环地址，身份隔离不等于企业用户认证。
