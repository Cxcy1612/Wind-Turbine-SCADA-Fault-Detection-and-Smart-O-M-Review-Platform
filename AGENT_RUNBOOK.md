# 风电机组历史复核 Agent 运行手册

## 用途和边界

本项目只做历史事件复核。Offline、Streaming、ConvAE、Fusion 由原有科研实验提供。本版本只读已归档结果，不重新训练或插值。采样间断不能确认停机，重构误差和预警不能确认部件损坏。需要人工复核的事件始终保留原始结论。审阅知识的适用范围后才能用于解释。

## 日常操作

在 VS Code 打开包含 `demo_agent.py` 的项目目录。Windows PowerShell 可直接复制以下命令。脚本使用自身目录定位项目，每次验收创建新目录。优先选择本机已经验证的 Python 3.12 运行时，其次尝试项目 .venv 和系统 python。三个入口都接受 `-Python '指定的 python.exe 路径'`。

```powershell
# 在包含 demo_agent.py 的项目根目录运行
$py = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
if (!(Test-Path -LiteralPath $py)) { $py = 'python' }
$env:PYTHONUTF8 = '1'
& $py --version
```

### 一键离线验收

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_offline_validation.ps1
$LASTEXITCODE
```

执行知识库测试、tests 目录测试、58 个事件双模式 BM25 对照、三个事件的 BM25 / Hybrid / Hybrid Rerank 专项。专项使用已有本地向量和重排模型，首次载入可能较慢。脚本不自动安装依赖、不主动下载模型。退出码 0 表示本轮全部验收通过，非 0 请看控制台和新生成的 result.json、RESULTS.md。完整离线运行另存 paired.json。

### 预演真实入口，不联网

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_event58.ps1 -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_smoke_test.ps1 -DryRun
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_event58.ps1 -DryRun -ReportMode legacy
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_smoke_test.ps1 -DryRun -ReportMode legacy
```

默认也是 Mock。只有显式加 `-Live` 才启用远端。不能同时使用 `-Live` 和 `-DryRun`。入口默认 Structured、BM25。`demo_agent.py` 的兼容默认值仍为 rule 和 legacy。

### 单次真实验证

下一条命令会调用付费服务。只有决定发送请求时才执行。先核实当前事件摘要、检索资料和问题均允许发给服务商。本地加载的全量 SCADA、模型权重和密钥不会进入模型消息。授权密钥在本地安全提示中输入，不写在命令、配置、聊天或报告里。脚本在单独的 PowerShell 进程内临时使用凭据，结束时清理。请勿把密钥作为命令参数。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_event58.ps1 -Live
```

每个任务最多 5 次真实 API 请求，包含超时、重试和重新生成。每次发送前显示剩余上限。建议先只跑这一条，复核结果后再决定是否进行额外测试。

单任务通过要求包括生成来源 deepseek、报告验证通过、没有规则降级、请求预算合规、事件身份和原始判断一致、存在人工复核和冲突、引用实际命中的重构误差资料。需要进一步人工检查知识解释是否切题、是否误认故障。0 次重新生成是理想结果。若先失败后修复成功，历史中仍应保留第一次失败。

### 自选真实对照与小规模冒烟

以下每条都是独立付费任务，按需单独运行。第一条只更换报告协议。第二条上限 15 次，覆盖 Event 58 联合取证、Event 36 间断、Event 49 无预警。遇到任务失败即停止后续事件，避免继续收费。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_event58.ps1 -Live -ReportMode legacy
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_live_smoke_test.ps1 -Live
```

入口可加 `-RetrievalMode hybrid` 或 `-RetrievalMode hybrid_rerank`。固定策略并不能固定模型的检索词，比较两组前请先对齐实际证据。不要把 Mock 调用数、模拟通过率当成付费任务的实测值。

### 直接运行演示

```powershell
& $py -B demo_agent.py --mode llm_agent --provider mock --report-mode structured --event-id 58 --query '结合知识库，为什么重构误差只能作为异常线索，不能直接确认设备故障？' --retrieval-mode bm25 --show-usage --debug-decision --debug-validation
& $py -B demo_agent.py --mode llm_agent --provider mock --report-mode structured --event-id 36 --query '数据间断能证明停机吗？' --retrieval-mode bm25
& $py -B demo_agent.py --mode llm_agent --provider mock --report-mode structured --event-id 49 --query '查看提前预警'
& $py -B demo_agent.py --mode llm_agent --provider mock --report-mode structured --query '什么是电压不平衡？' --retrieval-mode bm25
& $py -B demo_agent.py --mode llm_agent --provider mock --report-mode structured --interactive
& $py -B demo_agent.py --mode rule --event-id 58 --query '为什么需要人工复核？'
```

不指定 `--retrieval-mode` 时保留动态路由。需要独立复查同源工具时使用 `--independent-tools`。本程序的 `--json` 会输出较多本地状态，仅供本机受控环境查看，不要直接分享。验收脚本只保存状态、来源、用量、错误和必要检查结果。离线 paired.json 还含两个本地样例报告。

## 独立排查

```powershell
& $py -B diagnose_last_run.py
& $py -B diagnose_last_run.py --live
& $py -B diagnose_last_run.py --run-id 3b9701c762cc41eebda7a409e454732b
& $py -B -m unittest discover -s tests -p 'test_agent_reliability.py' -v
& $py -B -m unittest wind_kb_phase2.test_kb -v
& $py -B -m unittest discover -s tests -v
& $py -B evaluate_phase4b43.py
```

诊断程序只读 `.agent_logs/<run_id>.jsonl`。无参数选择最新轨迹，`--live` 只筛选历史 DeepSeek 记录，不会联网。最近实验都写入 `reports/agent_acceptance/` 下的不同时间戳目录，失败文件保留。`evaluate_phase4b43.py` 单独运行时仍按原路径生成报告。

| 现象 | 核查与处理 |
|---|---|
| Python 找不到或导入失败 | 选择之前的解释器并核对 .agent_deps、.rag_deps。可用 -Python 参数指定。无需重训模型 |
| timeout、transport、429 或 5xx | 核对网络、服务状态及限流情况。失败尝试占用预算，先离线验证，避免循环重试 |
| 401、403、402 | 本地检查账户授权、模型权限和余额。不要在脚本中填写密钥 |
| event_not_found、tool_error | 检查项目根目录、归档文件及事件编号。缺少分支时不能据此认定正常 |
| 检索模型或缓存不可用 | 检查 .rag_cache/models 和 vectors.sqlite3。可先切换 BM25，缺少本地模型时不能称混合检索验收通过 |
| invalid_json、schema_mismatch | 查出错节点并查看 validation_history。计划、决策和报告使用不同协议 |
| selection_scope、relation_scope | 核对本轮真实选项和 requires 依赖，不能复制旧 KC、修改编号或手动补入结论 |
| unsupported_assertion | 老协议需查看当轮声明和上下文。位置本身不能还原原文。优先在选择协议下复核 |
| invalid_answer、generation=rule | 说明已降级。保留错误记录，仍可使用本地规则和独立检测工具 |
| usage_complete=false | 只将 known_total_tokens 视为已知下限。不要当作完整账单 |
| 检查未通过但模型报告有效 | 检查 result.json 的 checks。可能模型没有选中本题要求的关键知识或分支。勿把技术成功等同于业务验收通过 |

## 报告协议和代码导航

入口经 `src/agent/llm_graph.py` 构建图。`llm_planner.py` 对计划和报告沿用 JSON 对象消息，取证通过原生工具调用及配对结果完成。模型决定用户意图、工具、补充或结束、证据、关系、局限及复核方向。`src/agent/executor.py` 校验参数和返回值。Evidence Gate 保持原有标准。不同事件、运行、机组或时间范围不能共用证据。

`src/llm/selection.py` 只为本轮检索通过的资料编制编号，并核对正式知识库中的原文和来源。KC 后缀由本轮范围及知识映射派生，用于识别串轮，不能当作永久文档 ID。`src/llm/schemas.py` 的动态 Schema 在请求中作为提示，在本地强制执行。五项都是不重复字符串数组。

| 字段 | 允许的选择 |
|---|---|
| selected_event_evidence | 本轮 E，必须覆盖必要分支 |
| selected_knowledge_choices | 实际 KC，绑定 K、chunk_id 和知识原文或经验证的领域关系 |
| evidence_relations | 可用的模型关系，需要对应 E |
| selected_limitations | 复核、间断、证据不足等条件 |
| selected_advice | 一到两条已提供且依赖齐全的复核建议 |

`structured_report.py` 仍保留旧五字段文本的本地回放接口，实际 Structured 路径只从编号生成正文。`answer_validator.py` 保留 Legacy 事实、来源、数字、故障和人工复核检查。字段不能由模型任意改写。来源记录区分 decision_source、facts_source、knowledge_source、advice_source、generation 和 fallback。临时 KC 与模型原始响应均不充当检测证据。

## 备份恢复

随附 ZIP 是源码覆盖包，包含本版源码、原有测试、验收脚本、配置清单、基础知识卡片和文件校验清单。保留原工作区后，先解压到临时目录，核对文件差异，再在已有项目副本上恢复对应文件。不要直接覆盖后来修改的版本。

备份不含密钥、环境目录、原始 SCADA、实验输出、缓存、模型文件、Git 或运行轨迹。恢复运行还需要原项目的 outputs、数据目录、reports/CARE_v1_Wind_Farm_C、.agent_deps、.rag_deps 和 .rag_cache。传感器字典来自 outputs 下的 parsed_feature_description.csv。缺少这些本地资源时无法仅凭源码包恢复真实实验环境。
