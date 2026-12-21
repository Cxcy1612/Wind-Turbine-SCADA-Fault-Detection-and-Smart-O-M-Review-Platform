"""结构化报告协议。模型选择要解释的关系和知识，本地从当前证据重建事实。"""
import re

from .answer_validator import _check_line, check_event_scope, render
from .context import evidence, knowledge, knowledge_text, required_event_refs
from .knowledge_claims import supported_relations
from .report_text import prepare_line
from .schemas import check_report_structure, STRUCTURED_REPORT
from .validation import ValidationError


# 每个关系显式声明依赖。是否允许还要看本轮 E 的实际值，不能仅凭名称推断状态。
_RELATIONS = {
    "window_difference": (["E1","E3"], "离线判断覆盖分析窗口，ConvAE 提前预警检查窗口前的回看期。"),
    "warning_lead": (["E3"], "回看期检出了窗口前预警，需要结合预警时序复核。"),
    "no_warning": (["E3"], "回看期未检出窗口前预警，不能据此排除其他时段的风险。"),
    "stream_scope": (["E2"], "流式统计只说明归档的相关告警段，不能代替整窗判断。"),
    "sensor_context": (["E5"], "测点排名用于确定复核顺序，不能据此确认传感器损坏。"),
    "model_conflict": (["E4"], "原融合记录标记了离线判断与时序证据的冲突，需要人工复核。"),
}
_LIMITS = {
    "human_review": "保留人工复核要求",
    "gap_not_shutdown": "采样间断不能证明停机",
    "no_diagnosis": "现有证据不足以确认设备故障或根因",
    "no_knowledge": "未取得本轮可安全引用的知识解释",
    "independent_records": "模型输出需要结合独立运行记录复核",
}


def _knowledge_choices(s, relations):
    """提供受限改写范例和完整原句。截断残句、未过 Gate 或不安全的内容都不提供。"""
    choices={}
    hits=knowledge(s)
    for ref,text in knowledge_text(s).items():
        phrases=[r.suggestion for r in relations.get(ref,())]
        if not phrases:
            # 其他主题只能摘录当前可见原句，不拼接不同来源或截断句内的条件。
            sentences=re.split(r"[。；;\n]",text)
            if len(text)<len(hits[ref]["content"]):
                sentences.pop()
            for sentence in sentences:
                sentence=sentence.strip()
                if not 4<=len(sentence)<=160:
                    continue
                try:
                    line=prepare_line("analysis",sentence,set())
                    _check_line(line,{ref:text},{},s,relations)
                except ValidationError:
                    continue
                phrases.append(sentence)
        if phrases:
            choices[ref]=phrases
    return choices


def report_options(s,*,catalog=None):
    """先算出本轮合法选择。发给模型的选项只是提示，返回后由本地独立重算。"""
    ev=evidence(s)
    required=required_event_refs(s) | ({"E0","E4"} & ev.keys())
    early=ev.get("E3",{})
    available=early.get("evidence_available") is True
    warning=early.get("pre_window_warning_detected")
    enabled={"stream_scope","sensor_context"}
    if available and type(warning) is bool:
        enabled.update(("window_difference","warning_lead" if warning else "no_warning"))
    required_relations=[]
    limits=[]
    if s["model_conflict"]:
        enabled.add("model_conflict")
        required_relations.append("model_conflict")
        required.update({"E1","E2","E3"} & ev.keys())
        required.add("E4")
    if s["requires_human_review"] or s["model_conflict"]:
        limits.append("human_review")
    if s["gap_risk"]:
        limits.append("gap_not_shutdown")
        required.add("E6")
    if s["guard_intent"]=="fault_explanation":
        limits.append("no_diagnosis")
    # 旧版文本回放仍使用原有检查。线上编号协议只使用已和审核库逐项核对的选项。
    choices=_knowledge_choices(s,supported_relations(s)) if catalog is None else catalog
    if s["retrieval"] and not choices:
        limits.append("no_knowledge")
    relations={name:dict(requires=refs,meaning=text) for name,(refs,text) in _RELATIONS.items()
               if name in enabled and set(refs)<=ev.keys()}
    return dict(available_event_ids=list(ev),required_event_ids=sorted(required),
                knowledge_choices=choices,relations=relations,required_relations=required_relations,
                limitations={k:_LIMITS[k] for k in dict.fromkeys(limits+["no_diagnosis","independent_records"])},
                required_limitations=limits)


def _interpretation(s, item, options, relations, texts):
    """每条解释只能由单个指定 K 支持。不能用另一个已引 K 或任何 E 掩盖错误绑定。"""
    ref,claim=item["ref"],item["claim"]
    if ref not in options["knowledge_choices"]:
        raise ValidationError("invalid_citation","citations","knowledge_claims","knowledge_scope")
    line=prepare_line("analysis",claim,set())
    _check_line(line,{ref:texts[ref]},{},s,relations)
    body=line.text.strip("。.")
    for rule in relations.get(ref,()):
        if rule.claim.fullmatch(body):
            return rule.name
    if any(body==prepare_line("analysis",phrase,set()).text.strip("。.")
           for phrase in options["knowledge_choices"][ref]):
        return "extract"
    raise ValidationError("unsupported_claim","grounding","knowledge_claims","unbound_claim")


def validate_and_render(s, draft):
    """只从通过检查的选择生成报告和可记录的来源代号，不向日志透传自由文本。"""
    check_report_structure(draft,STRUCTURED_REPORT)
    check_event_scope(s)
    options=report_options(s)
    selected=set(draft["selected_event_evidence"])
    if not selected<=set(options["available_event_ids"]):
        raise ValidationError("invalid_citation","citations","selected_event_evidence","unknown_reference")
    if not set(options["required_event_ids"])<=selected:
        raise ValidationError("invalid_citation","citations","selected_event_evidence","missing_event_reference")
    return assemble(s,draft,options)


def assemble(s,draft,options,*,local_bindings=None):
    """复用关系、复核和渲染保护。local_bindings 仅由本地编号解码器构造。"""
    selected=set(draft["selected_event_evidence"])
    fusion=evidence(s).get("E4")
    if fusion and (fusion["integrated_final_status"]!=s["model_status"]
                   or ("conflict" in fusion["three_source_relationship"])!=s["model_conflict"]
                   or (s["model_status"]=="review_required" and not s["requires_human_review"])):
        raise ValidationError("fusion_conflict","facts","evidence_relations","fusion_scope")
    relations=draft["evidence_relations"]
    limits=draft["limitations"]
    if not set(options["required_relations"])<=set(relations) or not set(options["required_limitations"])<=set(limits):
        raise ValidationError("fusion_conflict","semantics","limitations","missing_safeguard")
    if not set(limits)<=options["limitations"].keys():
        raise ValidationError("unsupported_claim","semantics","limitations","unknown_option")
    lines=[]
    for name in relations:
        choice=options["relations"].get(name)
        if not choice or not set(choice["requires"])<=selected:
            raise ValidationError("unsupported_claim","semantics","evidence_relations","relation_scope")
        # 冲突说明由共用渲染器强制保留，不重复输出。
        if name!="model_conflict":
            lines.append("证据关系　"+"".join(f"[{ref}]" for ref in choice["requires"])+choice["meaning"])
    claims=draft["knowledge_claims"]
    if options["knowledge_choices"] and not claims:
        raise ValidationError("invalid_citation","citations","knowledge_claims","missing_knowledge_reference")
    if not selected and not claims:
        raise ValidationError("invalid_citation","citations","report","empty_selection")
    hits=knowledge(s)
    if local_bindings is None:
        texts,rules=knowledge_text(s),supported_relations(s)
    bindings=[]
    for index,item in enumerate(claims):
        ref=item["ref"]
        try:
            kind=(_interpretation(s,item,options,rules,texts) if local_bindings is None
                  else local_bindings[index]["kind"])
        except ValidationError as error:
            # 位置来自单条解释，不把它错报成旧协议的 analysis 或暴露自由文本。
            error.issue["field"]="knowledge_claims"
            error.issue["claim_index"]=index
            raise
        bindings.append(dict(ref=ref,kind=kind))
        claim=" ".join(item["claim"].split())
        lines.append(f"[{ref}] 领域知识　{claim}（{hits[ref]['chunk_id']}）")
    for key in limits:
        if key not in {"human_review","gap_not_shutdown"}:
            lines.append("证据局限　"+_LIMITS[key]+"。")
    # 仅建议为开放内容，禁用内联引用及事实补写，复用数字、越权、诊断和因果检查。
    if local_bindings is None:
        _validate_advice(s,draft["advice"])
    provenance=dict(selected_event_evidence=sorted(selected),knowledge_claims=bindings,
                    evidence_relations=relations,limitations=limits)
    refs=sorted(selected)+list(dict.fromkeys(item["ref"] for item in claims))
    return render(s,draft,selected=selected,explanations=lines),refs,provenance


def _validate_advice(s,text):
    advice=prepare_line("advice",text,set())
    _check_line(advice,{}, {},s,{})
    if re.search(r"存在|发现|发出|产生|检出|没有|为正常|确认|取消|省略|免去|撤销|作废|"
                 r"(?:已|未|无|有)(?:提前|早期|窗口前)?(?:预警|告警)|[。;!?].",advice.text):
        advice.error("unsupported_claim","advice_scope")
    if "冲突" in advice.text and (not s["model_conflict"] or re.search("无冲突|否定冲突|并不冲突",advice.text)):
        advice.error("unsupported_claim","advice_scope")
