# Phase 4A　风电机组历史事件复核工作流

范围限定为本地历史复核。用 LangGraph StateGraph 编排只读工具、规则计划和确定性中文报告。没有外部大语言模型调用、在线追踪、Redis 或训练过程。目录中的历史实验结果只读。

## 本机启动

在 VS Code 打开包含 demo_agent.py 的项目根目录。Windows PowerShell 使用本次实际测试的解释器。已安装依赖和模型的本机可以直接运行。

```powershell
$runtime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python'
$env:Path = "$runtime;$env:Path"
$env:PYTHONUTF8 = '1'
python -V
python demo_agent.py --event-id 58 --query "为什么需要人工复核？" --show-plan --show-tools
python demo_agent.py --event-id 36 --query "数据间断能证明设备停机吗？" --show-trace
python demo_agent.py --query "sensor_140_std 是什么？"
python demo_agent.py --query "什么是电压不平衡？" --json
python demo_agent.py --interactive --session-id review
```

新机器在准备好 Phase 3 的模型、数据和 Python 环境后，向空的项目目录 .agent_deps 安装锁定版本。当前机器无需重复执行。锁定文件按 Windows Python 3.12.16 的实际安装结果生成。

```powershell
python -m pip install --only-binary=:all: --no-compile --target .agent_deps -r requirements-agent.txt
```

src/agent/__init__.py 只在导入 Agent 包时将该目录放至当前进程模块搜索路径前部。未修改解释器全局站点包。LangGraph 和 JSON Schema 依赖单独安装，原始 .rag_deps 和 .rag_cache 继续使用。项目本地目录隔离有别于独立 Python 进程隔离，若应用预先加载了其他版本的同名包，建议使用新终端运行入口。

交互模式输入 exit 或退出即可结束。加入 --json 时每轮输出一行 JSON。--event-id 只给第一轮指定事件，后续可用文字切换。另起进程会重新加载模型，无法通过同名会话恢复上一进程的对话。

## 状态和图

[实际编译图](reports/phase4a/20261219_221530_623874/workflow.mmd) 使用 graph.get_graph().draw_mermaid() 导出。额外指向 generate_report 的边用于预算保护。可直接阅读[最终实验报告](reports/phase4a/20261219_221530_623874/RESULTS.md)和[逐事件回归](reports/phase4a/20261219_221530_623874/regression.json)。

|节点或入口|主读取|主更新|
|---|---|---|
|Workflow.run、initial|请求、配置、同 thread 上轮检查点|session_id、run_id、user_query、max_steps、started、memory，清空各证据区和计数器|
|parse_request|文字与 CLI 编号|event_id、explicit_event、sensor、clarification|
|resolve_context|memory、显式编号、指代|event_id、sensor、clarification|
|classify_intent|问题、已解析实体|intent|
|create_plan|intent、缺参情况|task_plan、pending_tasks、stop_reason、evidence_status|
|select_tool|pending_tasks、预算|current_task、pending_tasks、routing_reason|
|execute_tool / retrieve_knowledge|当前任务、作用域、缓存|result、tool_cache、stats、tool_history、errors|
|update_evidence|工具结果、间断审计表|completed_tasks、farm_id、asset_id、model_evidence、sensor_evidence、knowledge_evidence、knowledge_sources、retrieval、knowledge_status、model_status、no_progress、time_gaps、gap_source|
|validate_evidence|允许引用的知识、原融合、审计事实|evidence_status、model_conflict、gap_risk、requires_human_review、reasons、standstill_check|
|decide_next_action|错误、冲突、知识缺口、预算|stop_reason、补充任务及 pending_tasks|
|generate_report|本轮事实、获准引用的知识|final_answer|
|finalize|执行结果和已确认实体|execution_status、memory、latency_ms，清空工具缓存和中间结果|
|节点公共包装|节点时间、路径、工具摘要|current_step、trace、预算保护状态|

状态字段采用覆盖语义。每轮新建 run_id，读取相同 thread_id 的检查点，继承已验证的事件编号与测点，释放该 thread 的上轮检查点后再执行。仅明确请求补充事件编号时，missing_event 标记允许将待补充问题保留一轮，用户可直接回复数字。切换事件会废弃原测点，无法解析指代时返回 needs_input。不同会话的检查点互不访问。当前实现按实例顺序处理，使用者应为不同用户分配互异且可信的 session_id。它不提供身份认证和跨进程持久化。

## 工具与任务规划

- 事件概览只查询 get_fusion_result，离线或流式专项问题可以分别使用 get_offline_prediction、get_streaming_episodes。提前预警专项使用 get_early_warning。
- 测点排名使用 get_sensor_errors，编号和已确认的测点追问使用 get_sensor_description。纯编号查询不读取完整模型。
- 事件综合分析、冲突分析、故障解释和数据质量复核使用 get_event_evidence 一次取得三路模型、测点及原融合。随后使用 search_knowledge_base。统一调用 Phase 3.5 的检索路由，复用预先读取的摘要和 retrieval_query，避免二次构建完整上下文。
- 历史案例先取 get_event_metadata，再调用 search_historical_cases，复用元数据。受限于同场不同机组、不同事件、时间及审核快照，工作流额外要求案例有可用时间。历史 Word 不在正式库内。
- 领域知识问题调用 search_knowledge_base，特定物理测点问题可选 search_sensor_knowledge。缺少明确边界、域外问题直接生成澄清或拒答，不运行模型。
- registry() 逐个注册 11 个函数。ToolSpec 记录只读属性、处理器、软超时、输入输出 JSON Schema、必填和可选字段。工具参数限制在可控子集，不能用用户输入替换事件对象、审核权限或文件。function_schema() 提供后续标准函数描述。工具异常只透出错误码。
- 默认 8 次工具调用，最多补查 2 次，最多 56 个图节点，最后两步保留给报告和结束。没有可补足的资料、连续两次无新证据、实际冲突、失败或预算触顶时均有明确停止原因。同步工具在返回后检查软超时，不能强行中断底层 ONNX 推理。
- 同一轮按会话、运行编号、事件、风场、机组、历史访问范围、工具及规范化参数复用结果。统一调用次数含复用，实际执行次数剔除复用。工具缓存随本轮结束释放。Phase 3.5 的推理缓存仍只保存向量或分数，每次查询重新过滤知识权限。

## 证据和报告

检索工具在排序后调用 check_knowledge。工作流对返回片段检查允许清单、拒绝清单及事件范围，只有通过的原文进入知识区。with_model 分开记录知识充分性与原始模型状态。没有调用知识工具时 knowledge_status 为 not_requested。最终 evidence_status 只会取 sufficient、insufficient_evidence、conflicting_evidence 或 out_of_domain。

原融合的 integrated_final_status、three_source_relationship 和 three_source_explanation 保持原值。跨越分析窗口终点的流式告警明细和窗口后间断不作为当前事件解释材料。原回放汇总和训练协议仍有回顾性限制，不能由此推出实时性能。当前工具没有独立启停日志通道。standstill_check 列出已查来源和未核实结论，不能用采样间断推断停机。对故障根因问题，即使找到了相关原理，仍保留根因证据不足的说明。

中文报告由 ChineseReport.generate 组织。数值来源键对应 model_evidence.evidence_source 或字典和审计表路径，知识引用保留 chunk_id、来源和章节。ReportGenerator 协议和 ToolSpec.function_schema 为下一阶段提供扩展点。接入生成器前仍需限制输入为已验证材料、限制工具权限并重新校验返回引用。本阶段没有调用生成模型。

## 日志、评测和复现

每轮完成后将操作轨迹保存到 .agent_logs/<run_id>.jsonl。会话名和查询内容用摘要替代，不写原始问题、完整返回值、绝对路径或异常栈。评测运行的轨迹在对应时间戳目录的 traces 下。仅本地查看，JSON 正文仍含用户输入和必要的证据，请勿在问题里提供密钥。

```powershell
python demo_agent.py --run-id "将此处替换为本机演示运行编号"
python -B -m unittest wind_kb_phase2.test_kb -v
python -B -m unittest discover -s tests -v
python -B evaluate_agent_workflow.py
```

[验收用例](evaluation/workflow_phase4a.json) 单独定义 18 条输入与预期工具、状态、事实或必要引用。每次评测新建独立目录并保存编译图、函数定义、逐例 JSON、五轮对话及隔离对照、58 事件回归及摘要。计时从状态初始化至图返回，含检查点，不含 Python 导入、图构造或最终写日志。首次请求含按需初始化模型。回归为同一进程内顺序运行，可能命中推理缓存。

程序完成、澄清、拒答和未查到实体分别记录。验收断言是开发者预设的可验证条件，无法替代独立人工标注。评测没有使用 138 条待审问题或封存测试集作为真值，没有生成 Token 指标。
