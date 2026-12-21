"""规则规划只声明需要的工具，不加载模型，不在问题中写入最终融合答案。"""
import re
from ..retrieval.router import route, HISTORY, MISSING
from .state import AgentState, Task
from .memory import EVENT

NEEDS_EVENT = {"event_overview","event_analysis","fault_explanation","early_warning_analysis",
               "historical_case_query","evidence_conflict","data_quality_query"}


def classify(s: AgentState) -> str:
    q = s["user_query"]
    if s["clarification"] or not q:
        return "unknown"
    if HISTORY.search(q):
        return "historical_case_query"
    if re.search("间断|缺测|数据质量|断点|采样缺失|时间缺失|数据缺失|停机吗",q):
        return "data_quality_query"
    if MISSING.search(q):
        return "knowledge_query"
    if s["sensor"] or re.search("哪个测点|哪个传感器|异常传感器|异常测点|测点排名|传感器排名|最异常", q):
        return "sensor_analysis"
    if re.search("复核|冲突|不一致|矛盾|分歧|离线.*预警",q):
        return "evidence_conflict"
    if re.search("离线检测结果|流式告警|流式检测结果|只看离线|只看流式",q):
        return "event_analysis"
    if re.search("预警|ConvAE|提前多久", q,re.I) and (
            s["event_id"] or re.search("它|该事件|这次|多久|是否|有没有",q)):
        return "early_warning_analysis"
    if re.search("概况|概览|基本信息|融合判断|融合结果|事件状态|overview",q,re.I):
        return "event_overview"
    if re.search("故障原因|故障解释|为什么异常|异常原因|根因|为什么.*故障",q):
        return "fault_explanation"
    if (re.search("分析|复盘|检测结果|情况如何|事件报告|异常吗|正常吗",q)
            or (s["event_id"] and q.startswith("它呢"))
            or EVENT.fullmatch(q.rstrip("。?"))):
        return "event_analysis"
    if re.fullmatch(r"(它|这个|那个|请帮忙|帮我看看|继续|为什么|怎么办|再说说)[呢吗?。]*",q):
        return "unknown"
    if route(EVENT.sub("",q)).query_type == "out_of_domain":
        return "out_of_domain"
    return "knowledge_query"


def task(tool: str, args: dict, reason: str, supplement: bool=False) -> Task:
    return Task(tool=tool, args=args, reason=reason, supplement=supplement)


def plan(s: AgentState) -> dict:
    intent, event, q = s["intent"], s["event_id"], s["user_query"]
    event_args = dict(event_id=event)
    need = intent in NEEDS_EVENT or (intent=="sensor_analysis" and not s["sensor"])
    if s["clarification"] or intent=="unknown" or (need and not event):
        return dict(missing_event=need and not event and not s["clarification"],
                    clarification=s["clarification"] or ("请补充需要复核的事件编号。" if need else
                    "请说明要查询的事件、测点或风电知识。"), stop_reason="missing_context")
    if intent=="out_of_domain":
        return dict(stop_reason="out_of_domain", evidence_status="out_of_domain")
    jobs = []
    if intent=="event_overview":
        jobs.append(task("get_fusion_result",event_args,"读取事件窗口与原始融合概览"))
    elif intent=="event_analysis" and re.search("离线检测结果|只看离线",q) and "流式" not in q:
        jobs.append(task("get_offline_prediction",event_args,"只核对窗口分类输出"))
    elif intent=="event_analysis" and re.search("流式告警|流式检测结果|只看流式",q) and "离线" not in q:
        jobs.append(task("get_streaming_episodes",event_args,"只核对事件关联告警"))
    elif intent=="early_warning_analysis":
        jobs.append(task("get_early_warning",event_args,"核对预警时段与提前量"))
    elif intent=="sensor_analysis":
        if s["sensor"]:
            jobs.append(task("get_sensor_description",{"sensor":s["sensor"]},"只查基础信号字典"))
        else:
            jobs.append(task("get_sensor_errors",event_args,"按预警期重构误差定位测点"))
    elif intent=="historical_case_query":
        jobs.extend([task("get_event_metadata",event_args,"建立事件与机组边界"),
                     task("search_historical_cases",dict(query=q,**event_args),"只查已审核的隔离案例")])
    else:
        if need:
            jobs.append(task("get_event_evidence",event_args,"一次取得融合、三路模型及测点证据"))
        elif s["explicit_event"]:
            jobs.append(task("get_event_metadata",event_args,"限定知识适用的风场和机组"))
        if intent=="event_analysis":
            q = "异常检测 模型预警 重构误差"
        elif intent=="fault_explanation":
            q = q + " 异常检测 故障确认"
        sensor_only = bool(re.search("对应哪个测点|哪个基础信号|对应什么传感器", q))
        jobs.append(task("search_sensor_knowledge" if sensor_only else "search_knowledge_base",
                         dict(query=q),"检索可解释模型证据或物理概念的资料"))
    return dict(task_plan=jobs,pending_tasks=jobs, routing_reason=jobs[0]["reason"])
