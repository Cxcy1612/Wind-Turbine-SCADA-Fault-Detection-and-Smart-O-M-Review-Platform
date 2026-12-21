"""协议替身。仅用于离线联调，按任务类别响应，绝不硬编码事件编号、决策或测量值。"""
from .base import encode,decode
from .prompts import PLAN_PROMPT,REPORT_PROMPT,REPAIR_DECISION,STRUCTURED_REPORT_PROMPT


def response(content=None, calls=None):
    msg={"role":"assistant","content":encode(content) if isinstance(content,dict) else content}
    if calls:
        msg["tool_calls"]=calls
    return {"choices":[dict(message=msg,finish_reason="tool_calls" if calls else "stop")]}


def function(name,args,cid):
    return dict(id=cid,type="function",function=dict(name=name,arguments=encode(args)))


def mock_report(ctx):
    f=ctx["locked_facts"]
    text="各项证据的覆盖时段需要分别理解。"
    advice="建议核对原始记录与测点变化。"
    if f["status"]=="conflicting_evidence":
        text="不同检测方法观察的时段不同，需要保留人工复核。"
        advice="建议比对预警时序与分析窗口。"
    elif f["status"]=="insufficient_evidence":
        text="现有材料不足以支持更多推断。"
        advice="建议核对独立运行记录。"
    elif not ctx["model_and_sensor_evidence"]:
        text="知识说明需要结合测点定义理解。"
    return dict(facts=f,citations=list(ctx["model_and_sensor_evidence"])+list(ctx["retrieved_knowledge"]),
                analysis=text,advice=advice)


def mock_structured_report(ctx):
    """离线协议替身。只读本轮提供的选项，与事件编号和具体预测数据无关。"""
    opts=ctx["report_options"]
    if opts.get("protocol")=="selection_v2":
        return dict(selected_event_evidence=opts["available_event_ids"],
                    selected_knowledge_choices=list(opts["knowledge_choices"])[:2],
                    evidence_relations=list(opts["relations"]),selected_limitations=opts["required_limitations"],
                    selected_advice=list(opts["advice_choices"])[:1])
    claims=[dict(ref=k,claim=choices[0]) for k,choices in opts["knowledge_choices"].items()][:2]
    return dict(selected_event_evidence=opts["available_event_ids"],knowledge_claims=claims,
                evidence_relations=list(opts["relations"]),limitations=opts["required_limitations"],
                advice="建议比对预警时序与分析窗口。" if "window_difference" in opts["relations"]
                       else "建议核对独立记录与资料来源。")


class MockClient:
    provider="mock"

    def __init__(self, scripted=None):
        self.scripted=list(scripted or [])

    def complete(self,payload,timeout):
        if self.scripted:
            item=self.scripted.pop(0)
            if isinstance(item,Exception):
                raise item
            return item(payload) if callable(item) else item
        messages=payload["messages"]
        sys=messages[0]["content"]
        ctx=decode(messages[1]["content"])
        intent=ctx["intent_hint"]
        if sys.endswith(PLAN_PROMPT):
            proposed={"event_overview":["get_fusion_result"],"early_warning_analysis":["get_early_warning"],
                "sensor_analysis":["get_sensor_description" if ctx["sensor"] else "get_sensor_errors"],
                "historical_case_query":["get_event_metadata","search_historical_cases"],
                "knowledge_query":["search_knowledge_base"]}.get(intent,["get_event_evidence","search_knowledge_base"])
            if intent=="knowledge_query" and ctx["explicit_event"]:
                proposed.insert(0,"get_event_metadata")
            if intent=="event_analysis":
                missing=ctx.get("evidence_requirements",{}).get("missing_evidence")
                if missing==["E1"]:
                    proposed=["get_offline_prediction"]
                if missing==["E2"]:
                    proposed=["get_streaming_episodes"]
            return response(dict(intent=intent,task_goal="核对本轮可用证据",required_evidence=["已授权的工具输出"],
                proposed_tools=proposed,needs_clarification=False,missing_parameters=[],
                completion_conditions=["所需工具已返回或证据不足"]))
        if sys.endswith(STRUCTURED_REPORT_PROMPT):
            return response(mock_structured_report(ctx))
        if sys.endswith(REPORT_PROMPT):
            return response(mock_report(ctx))
        if sys.endswith(REPAIR_DECISION):
            return response({"action":"finish"})
        done=[m for m in messages if m["role"]=="tool"]
        proposed=ctx["task_plan"]["proposed_tools"]
        if len(done)>=len(proposed) or (done and decode(done[-1]["content"]).get("error")):
            return response({"action":"finish"})
        name=proposed[len(done)]
        args={"event_id":ctx["event_id"]}
        if name=="get_sensor_description":
            args={"sensor":ctx["sensor"]}
        elif name.startswith("search_"):
            q=ctx["user_query"]
            if intent=="event_analysis":
                q="异常检测 模型预警 重构误差"
            elif intent=="fault_explanation":
                q+=" 异常检测 故障确认"
            args={"query":q}
            if name=="search_historical_cases":
                args["event_id"]=ctx["event_id"]
        return response(calls=[function(name,args,f"mock_{len(done)+1}")])
