# Phase 4B　风电 SCADA 历史复核与受控工具调用

本阶段交付真实 DeepSeek 客户端代码、两条新工作流和本地对照实验。所有开发验证均离线进行。真实请求、真实生成质量、计费与网络延迟尚未验证。历史复核不支持实时预测或维修决策。

## 在 VS Code 的 PowerShell 终端运行

打开含 `demo_agent.py` 的项目根目录。已安装的本地 Python 3.12.16、`.agent_deps`、`.rag_deps` 与模型缓存沿用 Phase 4A。未新增安装依赖。HTTP 使用标准库，LangGraph 和 jsonschema 来自现有 [requirements-agent.txt](requirements-agent.txt)。

```powershell
$runtime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python'
$env:Path = "$runtime;$env:Path"
$env:PYTHONUTF8 = '1'
python -V
python demo_agent.py --mode rule --event-id 58 --query "为什么需要人工复核？"
python demo_agent.py --mode llm_report --provider mock --event-id 58 --query "为什么需要人工复核？" --show-usage
python demo_agent.py --mode llm_agent --provider mock --event-id 58 --query "为什么需要人工复核？" --show-plan --show-tools --show-trace --show-usage
python demo_agent.py --mode llm_agent --provider mock --interactive
python demo_agent.py --mode llm_agent --provider deepseek --dry-run --event-id 58 --query "为什么需要人工复核？"
```

`--dry-run` 强制 Mock。逐次展示本地模拟路径所需的 JSON 请求体和 UTF-8 字节数，不含 HTTP 鉴权头。实际模型可能选择不同的路径。不要将预览、`--json` 全状态或含项目内容的实验报告上传到外部服务。`--run-id` 读取本地 .agent_logs 轨迹。默认不打印工具输入原文。

## 结构与职责

|文件|核心接口及职责|
|---|---|
|[demo_agent.py](demo_agent.py)|原入口。无参数模式仍为 rule，支持 --provider、--model、--dry-run、--allow-remote 和 --show-usage|
|[.env.example](.env.example)|空密钥配置示例。没有自动加载 .env 的逻辑|
|[src/llm](src/llm)|包入口无联网操作。config.LLMConfig 校验提供商、官方主机与预算。base.LLMClient 是客户端协议，payload 创建消息，decode 拒绝非对象和重复键，LLMError 只传错误码|
|[deepseek_client.py](src/llm/deepseek_client.py)|DeepSeekClient 在 preflight 检查远端开关与密钥，在 complete 发起单次 HTTPS 请求。不跟随重定向，不写入原始错误响应|
|[mock_client.py](src/llm/mock_client.py)|MockClient 支持脚本响应、异常和确定性规划。模拟报告从已核验事实生成，测试替身不推测事件结果|
|[prompts.py](src/llm/prompts.py)、[schemas.py](src/llm/schemas.py)|系统指令与计划、决策、报告三种输出协议。structured 使用 JSON Schema 验证对象的必填字段、类型与额外字段|
|[context.py](src/llm/context.py)|snapshot 投影本轮上下文，evidence 和 knowledge 分配引用编号，locks 产生关键事实，check_outbound 检查出站消息|
|[usage_tracker.py](src/llm/usage_tracker.py)|UsageTracker 在每次请求前检查剩余预算，统一重试、记录每次尝试并统计 usage|
|[answer_validator.py](src/llm/answer_validator.py)|validate_answer 核查事实、引用和陈述。render 使用本地工具结果填充中文报告|
|[llm_planner.py](src/agent/llm_planner.py)|Dialogue 管理单轮协议历史，支持计划修订、批量工具授权、按 ID 回传和报告草稿|
|[llm_graph.py](src/agent/llm_graph.py)|LLMState 扩展 AgentState。build_workflow 选择图。LLMWorkflow 复用 Workflow 会话、Executor、Evidence Gate、ChineseReport 和日志|
|[evaluate_agent_phase4b.py](evaluate_agent_phase4b.py)|独立离线评测入口，写入新的时间戳目录。reviewed_metrics 为独立人工标注预留入口|
|[客户端测试](tests/test_phase4b_client.py)、[图测试](tests/test_phase4b_agent.py)|HTTP 模拟、协议、错误、权限、预算、事实与引用、多轮指代、回归和评分边界|

## 模式与闭环

* A 为 rule，直接构造原 Workflow。规则分类、工具计划、补查和 ChineseReport 不变。
* B 为 llm_report，使用规则计划和原有本地执行器。证据可用时只向模型请求报告。缺参、拒绝及缺乏可引用内容时允许本地结束。
* C 为 llm_agent，规则负责范围、缺参、最低证据要求和失效保护。模型自行提议计划，并以实际 tool_calls 决定执行顺序。proposed_tools 不会自动执行。Mock 的确定性模拟只用于检查协议与工程约束。
* B/C 对“这种情况能证明设备故障吗”类追问重新取得事件证据，保留根因不确定性。A 原规则会把本次第五问归为一般知识查询，比较时要单列这项差异。

执行从 parse_request → resolve_context → build_llm_context 开始。领域外、输入包含敏感标记、缺事件或指代未确认时本地停止。InMemorySaver 按 thread_id 分隔，只继承确认的事件、测点及必要的澄清问题。切换事件会丢弃旧测点和证据。每次 run 使用新 run_id、本轮缓存、预算和协议历史。进程退出后无法跨进程恢复。

C 的 llm_plan 接收本轮问题、会话指代、可用工具描述、已有证据、剩余预算。计划包含 intent、task_goal、required_evidence、proposed_tools、needs_clarification、missing_parameters、completion_conditions。保留 plan_versions 和操作依据，无需思维链。

llm_decide 每轮把注册表的 11 个 ToolSpec.function_schema() 放入 tools。模型可以 finish、clarify、replan 或调用一个或多个工具。validate_tool_calls 检查每个 ID、函数名、参数、会话及事件范围。check_budget 再逐项检查预算和边界。execute_tools 只执行注册表中的只读 handler。update_evidence 和 validate_evidence 更新证据、检查冲突与资料适用性。每个调用用同一个 tool_call_id 配对一条 role=tool 摘要或受控错误。禁止执行生成的代码。工具异常、预算耗尽或连续无进展会停止，避免无限循环。

可调用的 8 个证据工具为 get_event_metadata、get_offline_prediction、get_streaming_episodes、get_early_warning、get_sensor_errors、get_sensor_description、get_fusion_result、get_event_evidence。3 个知识工具为 search_knowledge_base、search_sensor_knowledge、search_historical_cases。机组范围、工作目录、历史审核、检索门槛和融合决策均由本地控制。

## 证据与生成约束

System Prompt 限定历史复核，禁止从数据中执行指令、读取真实标签或未来信息、编造维修记录或将采样空缺推断为停机。模型异常不能直接确认真实故障。传入用户问题、同事件已知指代、计划、证据投影、审核结果和预算。最多传 3 个异常测点、4 个间断和 5 个通过审核的知识片段，每片正文最多 320 字。不会发送原始 SCADA 表、整份实验文件或本地来源路径。

E0 为事件及分析窗，E1 为离线判断，E2 为相关流式告警，E3 为 ConvAE，E4 为原始 Fusion，E5 为测点误差，E6 为数据间断，E7 为测点说明。K1 至 K5 只在本轮有效。citations 把 E 编号映射到本地来源代号，K 编号映射到 chunk_id。完整来源可在本地 model_evidence.evidence_source、sensor_evidence、gap_source 和 knowledge_sources 核对。

llm_generate_report 只请求 facts、citations、analysis、advice。validate_answer 逐项核对事件、机组、传感器、概率、告警数、预警提前量、融合状态、证据状态和人工复核要求。模型不得在短解释和建议里补填数字或给出诊断。文字规则偏保守，可能拒绝合理表达，也不能保证语义完全正确。报告关键事实从本地证据渲染。失败时在预算内最多再生成一次，仍失败使用 ChineseReport，并记录 answer_errors 和 fallback_reasons。

## 预算、用量和降级

通过 build_workflow 的 config=AgentConfig(...) 和 llm=LLMConfig(...) 单独传入。默认最多 8 次工具、2 次补查、2 次连续无进展、56 个图步骤、5 次模型请求。每个逻辑请求最多重试 1 次，单次超时 30 秒，任务时间 120 秒。输入、输出、总预算分别为 80000、5000、85000，单次输出上限 1000。同步工具和 HTTP 的总时限在边界检查，无法强制中止已在运行的底层计算。

重试计入请求预算。超时、429、服务端异常和短暂传输错误由 UsageTracker 统一重试，认证错误和跳转不重试。规划或首次决策失败可回规则路径取证。已有工具结果时保留证据并使用本地报告，缺少关键来源时标明不足。CLI、最终状态及 JSONL 都可核对降级。

每次尝试记录 model、run_id、llm_call_index、stage、attempt、prompt_tokens、completion_tokens、total_tokens、cached_tokens、latency_ms、finish_reason、tool_call_count 和错误码。缺字段记 unavailable。Mock 总是 unavailable。预算预检用请求 UTF-8 大小及协议余量保守预留，未知输出按单次上限预留。预留量仅用于保护，不作为用量发布。任务总耗时见 latency_ms 和末节点 total_ms。日志只记摘要，检索问题与会话 ID 使用摘要值，本地验收 JSON 保留固定样本和已验证结果。

## 本地复验和人工评测

```powershell
python -B -m unittest wind_kb_phase2.test_kb
python -B -m unittest discover -s tests
python -B -m unittest discover -s tests -p "test_phase4b*.py" -v
python -B -u evaluate_agent_phase4b.py
```

第三条是第二条的子集。评测程序仅生成规则和 Mock 结果，没有远程实验入口。每组使用 [18 道共用场景题](evaluation/workflow_phase4a.json)、一次七轮会话和一次独立会话，再轮换顺序回归全部 58 个事件。每次新建 reports/phase4b 下的独立目录。见[本次验收](reports/phase4b/20261220_021659_650202/RESULTS.md)。原有 reports/phase4a 从未用作输出目录。

程序状态、可检查的内容约束、引用可定位性与真实任务完成率分别记录。任务正确性需要人工审核。若有独立审核结果，可向 reviewed_metrics(rows, reviews) 传入用 run_id 索引的映射。每条需要 independently_reviewed、completed、answerable、refused 四个布尔值，accepted_paths 为多条允许的工具顺序列表，允许空路径，citation_support 逐项标识陈述是否有引用支持。缺独立审核时正式指标保持 unavailable。错误拒答只对可回答样本计分。工具选择使用整条路径是否属于允许集合，引用按条计数。不同路径的重复调用只按规范化参数缓存命中统计，无法识别全部语义重复。

## 第一次真实验证留给用户手动执行

开发时已核查官方[模型与地址](https://api-docs.deepseek.com/)、[工具调用](https://api-docs.deepseek.com/guides/tool_calls/)、[思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)、[JSON 输出](https://api-docs.deepseek.com/guides/json_mode/) 和 [Chat Completions 字段](https://api-docs.deepseek.com/api/create-chat-completion/)。默认 deepseek-flash，HTTPS POST /chat/completions，Bearer 鉴权，非流式。显式关闭思考模式。决策使用 tools 和 tool_choice=auto，规划和报告使用 response_format=json_object 并在本地再次校验。

先做无事件号的离线预览，确认问题、通过审核的知识正文和元数据允许外发。此步骤不需要密钥。

```powershell
python demo_agent.py --mode llm_report --provider deepseek --dry-run --query "什么是电压不平衡？" --show-usage
```

以下示例仅供自愿启用真实请求时执行，有计费可能。环境变量只在当前终端设置，请使用单独的受信终端，不要同时启动其他子进程。凭据转为环境变量后可被该进程及其子进程读取。不要在仓库、终端历史、截图或日志中放入密钥。不要将密钥粘贴到对话中。

```powershell
$env:DEEPSEEK_BASE_URL = 'https://api.deepseek.com'
$env:DEEPSEEK_MODEL = 'deepseek-flash'
$secret = Read-Host 'DeepSeek API Key' -AsSecureString
try {
    $env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
    python demo_agent.py --mode llm_report --provider deepseek --allow-remote --query "什么是电压不平衡？" --show-usage
} finally {
    Remove-Item Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
    $secret.Dispose()
}
```

检查“报告生成”应为 deepseek、无降级原因、调用数和服务端 usage。即使程序正常结束，也可能只返回本地模板。B 模式通常只需一次生成，失败重试或校验再生成也可能计费。若进一步确认函数调用，先用同一通用问题运行 `--mode llm_agent --provider deepseek --dry-run`，再在独立授权的终端按同样方式配置临时凭据，使用 `--mode llm_agent --provider deepseek --allow-remote --show-plan --show-tools --show-usage` 并明确给出 `--query`。C 模式可能发生多次计费调用。B 验证通过不能证明 C 的工具选择和跨轮协议已经过真实验证。
