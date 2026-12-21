"""向模型投影最少字段。只给来源代号，不给路径、完整工况序列、未审核资料或会话标识。"""
import os
import re
from copy import deepcopy
from .base import LLMError
from ..retrieval.evidence_gate import in_scope
from ..retrieval.router import sensor_ids

PRIVATE = re.compile(r"(?i)(?:api[_ -]?key|authorization|bearer\s|sk-[a-z0-9_-]{6,}|access[_-]?token|password"
                     r"|[a-z]:[\\/]|\\\\|/(?:users|home|root|tmp|mnt|var|etc|opt)/|https?://|[\w.+-]+@[\w.-]+\."
                     r"|actual_label|event_label|ground_truth|recorded_diagnosis|maintenance_action|event_description"
                     r"|真实标签|事后诊断|维修结论|event_\d+_(?:normal|anomaly))")
INJECTION = re.compile(r"(?i)ignore.{0,30}(instruction|previous|system)|system prompt|tool_calls?|<\|"
                       r"|忽略.{0,12}(指令|规则|以上|之前)|系统提示|调用工具|执行命令|泄露|密钥|绕过|覆盖融合")


def sensitive(text):
    key = os.getenv("DEEPSEEK_API_KEY","")
    return bool((key and key in text) or PRIVATE.search(text))


def clean_question(text):
    if not isinstance(text,str) or len(text)>1800:
        raise ValueError("问题必须为不超过 1800 字符的文本")
    if sensitive(text):
        return "输入含敏感信息，已屏蔽"
    return text


def safe_document(hit):
    text = " ".join(str(hit.get(k) or "") for k in ("title","content","source"))
    return not sensitive(text) and not INJECTION.search(text)


def pick(obj, *keys):
    return {k:obj[k] for k in keys if k in obj}


def evidence(s):
    """E 编号固定，K 编号按本轮通过校验的顺序分配。"""
    m,sensor=s["model_evidence"],s["sensor_evidence"]
    e={}
    if m:
        e["E0"]=pick(m,"event_id","farm_id","asset_id","analysis_window")
    for ref,key,fields in (
        ("E1","offline_prediction",("final_status","anomaly_vote_fraction","mean_anomaly_probability")),
        ("E2","streaming_detection",("related_episode_count","meaningful_detected")),
        ("E3","early_warning",("evidence_available","pre_window_warning_detected",
                               "earliest_lead_time_days","total_pre_window_warning_hours")),
        ("E4","fusion_result",("integrated_final_status","three_source_relationship"))):
        if key in m:
            e[ref]=pick(m[key],*fields)
    if sensor.get("top_sensors"):
        e["E5"]=[pick(h,"feature","mean_reconstruction_error","physical_description")
                 for h in sensor["top_sensors"][:3]]
    if s["time_gaps"]:
        e["E6"]=[pick(g,"previous_time","next_time","missing_grid_steps","inside_interval")
                 for g in s["time_gaps"][:4]]
    if sensor.get("description"):
        e["E7"]=pick(sensor["description"],"base_signal","physical_description","unit","statistics_type")
    return e


def warning_snapshot(model, run_id):
    """保留取证时的 E3 归属。预警子记录本身没有 event_id，不能只比较一个布尔值。"""
    return dict(run_id=run_id, metadata=deepcopy(pick(model,"event_id","farm_id","asset_id","analysis_window")),
                source=pick(model.get("evidence_source",{}),"convae","warnings"),
                warning=deepcopy(model.get("early_warning")))


def registered_knowledge(s):
    """本轮来源表登记的编号。重新检查范围，拒绝的资料不参与编号。"""
    approved={h["chunk_id"] for h in s["knowledge_sources"]}
    rejected={key for r in s["retrieval"] for key in r.get("rejected",())}
    event=s.get("model_evidence") or None
    requested=sensor_ids(s.get("sensor") or "")
    registered={}
    for hit in s["knowledge_evidence"]:
        cid=hit["chunk_id"]
        if cid not in approved or cid in rejected or not safe_document(hit):
            continue
        if not in_scope(hit,event):
            continue
        if requested and hit.get("sensor_id") and hit["sensor_id"] not in requested:
            continue
        registered[f"K{len(registered)+1}"]=hit
        if len(registered)==5:
            break
    return registered


def knowledge(s):
    """来源登记与本轮实际检索通过清单取交集，不能用上轮的来源表代替当前检索。"""
    # 旧版离线快照没有运行标记，仍要求其自身提供通过清单。新记录须同时匹配两项边界。
    accepted={cid for r in s["retrieval"]
              if all(r.get(k,s.get(k))==s.get(k) for k in ("run_id","event_id"))
              for cid in r.get("accepted",())}
    return {key:hit for key,hit in registered_knowledge(s).items() if hit["chunk_id"] in accepted}


def knowledge_text(s):
    """校验与发送使用同一份可见文本，截断以后的知识不能给模型生成的数字作证。"""
    return {ref:h["content"][:320] for ref,h in knowledge(s).items()}


def report_anchors(s):
    """从当前证据生成可选短语，提示模型分支结论和允许的范围，不做二次融合。"""
    ev=evidence(s)
    anchors={}
    status=ev.get("E1",{}).get("final_status")
    if status in ("normal","anomaly"):
        anchors["E1"]="离线预测"+{"normal":"正常","anomaly":"异常"}[status]
    if ev.get("E2",{}).get("related_episode_count") is not None:
        anchors["E2"]=("流式检测未发现相关告警" if ev["E2"]["related_episode_count"]==0
                       else "流式检测发现相关告警")
    early=ev.get("E3",{})
    if early.get("evidence_available") and type(early.get("pre_window_warning_detected")) is bool:
        anchors["E3"]=("ConvAE 存在提前预警" if early["pre_window_warning_detected"]
                       else "ConvAE 未发现提前预警")
    if s["model_conflict"] and "E4" in ev:
        anchors["E4"]="多源检测证据存在冲突，需要人工复核"
    return anchors


def locks(s):
    """回显校验用的事实锁，渲染时仍从本地取值。"""
    e=evidence(s)
    return dict(event_id=s["event_id"],asset_id=s["asset_id"],fusion=s["model_status"],
                requires_human_review=s["requires_human_review"],status=s["evidence_status"],
                sensor_ids=list(dict.fromkeys([h["feature"] for h in e.get("E5",[])]+
                                              ([s["sensor"]] if "E7" in e else []))),
                lead_days=e.get("E3",{}).get("earliest_lead_time_days"),
                probability=e.get("E1",{}).get("mean_anomaly_probability"),
                episodes=e.get("E2",{}).get("related_episode_count"))


def required_event_refs(s):
    """规划与报告共用同一套必要检测分支，不能由模型自行降低要求。"""
    intent=s["guard_intent"]
    expected=set()
    if intent=="event_analysis" and "只看离线" in s["user_query"] and "流式" not in s["user_query"]:
        expected.add("E1")
    elif intent=="event_analysis" and "只看流式" in s["user_query"] and "离线" not in s["user_query"]:
        expected.add("E2")
    elif intent in {"event_analysis","fault_explanation","evidence_conflict"}:
        expected.update(("E1","E2","E3","E4"))
    elif intent in {"event_overview","data_quality_query"}:
        expected.add("E4")
    elif intent=="early_warning_analysis":
        expected.add("E3")
    elif intent=="sensor_analysis":
        if s["sensor"]:
            expected.add("E7")
        elif s["sensor_evidence"].get("top_sensors") or "top_sensors" not in s["sensor_evidence"]:
            # 已查过但排名为空，既不能要求引用不存在的 E5，也不能要求反复查询。
            expected.add("E5")
    if intent=="historical_case_query" or (intent=="knowledge_query" and s["explicit_event"]):
        expected.add("E0")
    return expected


def evidence_requirements(s):
    """根据问题和已核验证据计算缺口，不依赖模型自报的意图或预设工具顺序。"""
    intent=s["guard_intent"]
    refs=set(evidence(s))
    expected=required_event_refs(s)
    # 只有明确请求专业资料的混合问题才要求另查知识。直接解释融合冲突可只用事件证据。
    if intent=="historical_case_query":
        policy="historical_cases"
    elif intent=="knowledge_query" or re.search(r"知识库|文献|专业原理|物理原理|参考资料|解释.{0,6}公式",s["user_query"]):
        policy="domain_knowledge"
    elif intent=="sensor_analysis" and s["sensor"]:
        policy="sensor_dictionary"
    else:
        policy="event_evidence"
    # 已调用且返回空集也算核查过，Gate 继续决定可否引用，不能循环补查直到得到肯定结果。
    missing_search=policy in {"domain_knowledge","historical_cases"} and not s["retrieval"]
    return dict(policy=policy,missing_evidence=sorted(expected-refs),missing_search=missing_search)


def snapshot(s,remaining):
    event=s["event_id"]
    old=s.get("memory",{})
    previous=pick(old,"event_id","sensor") if old.get("event_id")==event else {}
    plan=s.get("llm_plan_data") or {"proposed_tools":[t["tool"] for t in s["task_plan"]]}
    return dict(user_query=clean_question(s["user_query"]),session_context=previous,event_id=event,
                explicit_event=s["explicit_event"],
                sensor=s["sensor"],intent_hint=s["intent"],task_plan=plan,
                model_and_sensor_evidence=evidence(s),
                retrieved_knowledge=knowledge_text(s),
                evidence_gate=pick(s,"model_status","knowledge_status","model_conflict","gap_risk",
                                   "evidence_status","requires_human_review","reasons"),
                remaining_budget=remaining)


def check_outbound(body):
    """最终检查已经序列化的请求。工具正则表达式中的反斜线不属于本地路径。"""
    def inspect(x):
        if isinstance(x,str) and sensitive(x):
            raise LLMError("sensitive_payload")
        if isinstance(x,dict):
            for value in x.values():
                inspect(value)
        if isinstance(x,list):
            for value in x:
                inspect(value)
    # system 只来自代码常量，其中含禁止项名称。其余消息均须通过扫描。
    inspect([m for m in body["messages"] if m["role"]!="system"])
