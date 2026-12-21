# Phase 4A　本地规则工作流基线

只供历史复核。使用实际 LangGraph、ONNX CPU、Phase 1 公开证据和 Phase 3.5 检索。原始记录均在本目录。首次请求包括加载本地模型。耗时从本轮状态初始化至图返回，含检查点，排除 Python 导入、图构造及最后写日志。场景和事件依次执行，未以多次重复估计方差。

[工作流 Mermaid](workflow.mmd) · [函数描述](functions.json) · [统计汇总](summary.json) · [五轮会话和隔离对照](sessions.json) · [58 事件逐条比对](regression.json)

## 结果口径

18 个场景检查设计者预设的工具序列、状态及部分内容或引用约束。预期字段未涵盖完整回答，无独立人工标注，故不报告正式任务正确率、工具选择准确率或生成模型消耗。13 次 completed 表示工作流正常结束，其中也可能需要人工复核或无法得出结论。2 次未查到实体、2 次请求澄清、1 次域外拒答均为预期的终止分支。

|样本|调用次数|实际执行|检索|重排|重复|工具缓存命中|补查|平均 ms|P95 ms|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|18 个场景含冷启动|21|21|10|3|0|0|0|424.14|1551.71|
|后 17 个场景|19|19|9|2|0|0|0|101.00|298.38|
|58 事件回归|116|116|58|58|0|0|0|271.55|450.53|

图构造 10.28 ms，首次请求 5917.49 ms。统计的是端到端图耗时，后 17 个问题的任务组成不同，不能视为相同问题的加速实验。工具缓存只限本轮，底层推理缓存独立。参数通过校验 21/21 和 116/116，其中对不存在的事件发出的合法查询仍可能返回实体未找到。

指定证据不足场景 5/5 符合预期。故障根因问题另外保留无法定因的约束。会话切换、跨会话隔离、同事件追问和测点指代全部通过。58 条原融合状态、证据关系和解释逐字段匹配。27 条明确冲突全部保持冲突及人工复核标记。原归档共 40 条需复核，17 条异常，1 条正常。

## 逐例记录

|请求|意图|调用链|证据|停止原因|耗时 ms|节点记录|
|---|---|---|---|---|---:|---|
|[为什么需要人工复核?](conflict.json)|evidence_conflict|get_event_evidence → search_knowledge_base|conflicting_evidence|model_conflict|5917.49|[JSONL](traces/1bed1d1eab784c01b20c374ec6d40727.jsonl)|
|[请分析 Event 49](normal.json)|event_analysis|get_event_evidence → search_knowledge_base|sufficient|completed|781.28|[JSONL](traces/521222bbab5147e6b666325d9f15feb8.jsonl)|
|[请分析 Event 55](anomaly.json)|event_analysis|get_event_evidence → search_knowledge_base|sufficient|completed|115.61|[JSONL](traces/c84b016aa6154ef4ac184e3ee51d0098.jsonl)|
|[数据间断能证明设备停机吗?](gap.json)|data_quality_query|get_event_evidence → search_knowledge_base|insufficient_evidence|insufficient_evidence|99.71|[JSONL](traces/d854dfa38ed34e6c8a69343958c8b891.jsonl)|
|[sensor_140_std 是什么?](sensor.json)|sensor_analysis|get_sensor_description|sufficient|completed|13.91|[JSONL](traces/74f3d14ed84d4c6390f18e1b1fae7cf3.jsonl)|
|[高压电网第二相电压波动意味着什么?](phase.json)|knowledge_query|search_knowledge_base|sufficient|completed|177.65|[JSONL](traces/ea5e0962c77846cd809c8e4989197ee4.jsonl)|
|[voltage unbalance](balance_en.json)|knowledge_query|search_knowledge_base|sufficient|completed|88.82|[JSONL](traces/b8a86342a55f46a6b03d66b47b2643fd.jsonl)|
|[什么是电压不平衡?](balance_cn.json)|knowledge_query|search_knowledge_base|sufficient|completed|93.74|[JSONL](traces/5acc688317a74ed5b2324bfb759dd81c.jsonl)|
|[sensor_999999_std 是什么?](bad_sensor.json)|sensor_analysis|get_sensor_description|insufficient_evidence|sensor_not_found|16.35|[JSONL](traces/46751ce91353402daf77564c8ec77078.jsonl)|
|[分析 Event 999999](bad_event.json)|event_analysis|get_event_evidence|insufficient_evidence|event_not_found|17.32|[JSONL](traces/622192211bc14feb9d96e9bb25f38204.jsonl)|
|[齿轮箱维修扭矩是多少?](missing_manual.json)|knowledge_query|search_knowledge_base|insufficient_evidence|insufficient_evidence|18.05|[JSONL](traces/4244f9305ac946078769bfcb8c77921e.jsonl)|
|[量子隧穿效应是什么?](outside.json)|out_of_domain|无|out_of_domain|out_of_domain|7.61|[JSONL](traces/310645ccc8314fcc8e51f7be0168793b.jsonl)|
|[Event 49 概览](overview.json)|event_overview|get_fusion_result|sufficient|completed|16.19|[JSONL](traces/aac4d8aec5a047c2a528d4ff70709cec.jsonl)|
|[Event 58 是否有提前预警?](warning.json)|early_warning_analysis|get_early_warning|sufficient|completed|19.39|[JSONL](traces/fa3d3c00fa354ddc95ae157abf3092bd.jsonl)|
|[Event 55 的故障原因是什么?](cause.json)|fault_explanation|get_event_evidence → search_knowledge_base|insufficient_evidence|insufficient_evidence|159.12|[JSONL](traces/bfab36a38d0f4cf091465b5b1821c089.jsonl)|
|[Event 36 有没有相似案例?](cases.json)|historical_case_query|get_event_metadata → search_historical_cases|insufficient_evidence|insufficient_evidence|75.35|[JSONL](traces/7aef51bb3e234270a5f5b2998b7db567.jsonl)|
|[它为什么需要人工复核?](missing_event.json)|evidence_conflict|无|insufficient_evidence|missing_context|8.91|[JSONL](traces/851b5a9661be4d60b8d49851dc77453f.jsonl)|
|[它呢?](ambiguous.json)|unknown|无|insufficient_evidence|missing_context|8.06|[JSONL](traces/c5e3854650f14152b297783d65796f08.jsonl)|

## 多轮记录

1. 帮我分析 Event 58。　Event 58，event_analysis，conflicting_evidence，[轨迹](traces/c0e6595252d34e3680c87d2b1c36e819.jsonl)
2. 它为什么需要人工复核?　Event 58，evidence_conflict，conflicting_evidence，[轨迹](traces/e8da2fe9df454035a5045f7f11e6ea58.jsonl)
3. 哪个传感器异常最明显?　Event 58，sensor_analysis，sufficient，[轨迹](traces/6e251b59de544184842f84b88bba080f.jsonl)
4. 这个传感器的物理意义是什么?　Event 58，sensor_analysis，sufficient，[轨迹](traces/96d21d81895648c69d45d9a0b65b9759.jsonl)
5. 再分析一下 Event 36。　Event 36，event_analysis，sufficient，[轨迹](traces/4964c277210d429a8ceea9e36bac2386.jsonl)

本目录 82 份 JSONL 覆盖 18 个独立场景、5 轮连续对话及 1 次跨会话对照、58 个事件。每份记录的运行编号、节点序号和终止节点已核对。没有保存完整问题、原始告警行、知识全文或本机绝对路径到 JSONL。
