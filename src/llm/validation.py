"""报告校验的受控诊断信息。字段、规则和修复提示均来自本地，不记录模型原文。"""
import re
import unicodedata
from .base import LLMError
from .context import INJECTION, sensitive, knowledge, knowledge_text, locks, evidence


HINTS = {
    "invalid_response": "只生成一条完整的报告消息。",
    "invalid_json": "只返回一个合法的 JSON 对象，避免 Markdown 围栏、重复键及非有限值。",
    "schema_mismatch": "按示例保留四个字段和规定类型，不要增加额外字段。",
    "missing_required_field": "补齐所列必填字段，facts 原样复制 locked_facts，包括空值。",
    "unsupported_number": "删除不受支持的数值、单位或比例。知识公式须与被引原句相符，事件数字交给本地程序填写。",
    "invalid_citation": "citations 使用本轮 E/K 编号数组，包含全部 E 和至少一条可用 K（如有），不要用文档 ID。",
    "invalid_text_format": "使用简短中文纯文本和常规标点，不使用 Markdown、控制字符或装饰符号。",
    "unsupported_claim": "删除没有证据支持的陈述。仅解释已核对的检测结果、时间范围与局限。",
    "fusion_conflict": "原样保留融合状态及复核标志。存在多源冲突时在分析中明确写出需要人工复核。",
    "unsupported_fault_diagnosis": "删除故障、停机、维修事实和具体原因的断言。可指出现有证据不足以确认设备故障。",
    "fact_mismatch": "facts 的每个字段都必须与 locked_facts 值和类型一致，不能自行推断。",
}

REPAIRS = {
    "warning_scope": "预警来源与本轮事件不一致，不能补写或更换事件。",
    "knowledge_scope": "只选择本轮 knowledge_choices 中存在的 K 和对应解释。",
    "unbound_claim": "每条 claim 只复制对应 K 下的一条完整解释，不能追加结论。",
    "relation_scope": "仅选择 relations 提供的关系名，并选中其 requires 的全部 E。",
    "missing_safeguard": "保留 required_relations 和 required_limitations 的全部键名。",
    "unknown_option": "仅可使用本轮 limitations 中的键名。",
    "advice_scope": "建议只写核对对象，不添加结论、诊断、数量或额外句子。",
    "metric_unit": "单位与指标不匹配或混用了多个单位。删除正文数字和单位，改用检测结果短语。",
    "event_id_scope": "事件编号缺少匹配的本轮 E0 或格式不明确。删除编号，改用“该事件”，不可改写其他事件编号。",
    "asset_id_scope": "机组编号必须与本轮 E0 对应。请使用“本机组”，不在正文填写编号。",
    "reconstruction_error": "测点和重构误差必须成对匹配 E5。删除明细数字，由本地程序展示。",
    "no_matching_cited_definition": "删除无依据的业务数字，事件数值和编号由本地填入，知识数字仅可用于所引原公式。",
    "empty": "该字段不能为空，请给出一条基于本轮证据的简短中文说明。",
    "too_short": "正文至少需要四个有效字符，请保留完整含义。",
    "too_long": "请将该字段缩短至 160 个字符以内。",
    "invisible": "移除零宽字符、方向控制符等不可见字符，重新输出纯文本。",
    "control": "移除控制字符，仅使用普通空格、标点或常规换行。",
    "unsupported_symbol": "移除不支持的装饰字符、表情或 Markdown，改用中文常规标点。",
    "underscore": "移除正文中的下划线。状态用 report_anchors 的中文短语表达，内部状态码和测点编号留在 facts。",
    "advice_prefix": "仅将 advice 改为以“建议核对”“建议比对”“建议复核”或“建议检查”开头的复核建议。",
    "missing_human_review": "analysis 必须明确保留人工复核要求。不要改变原融合判断。",
    "offline_status": "核对 E1 离线窗口判断，不能把它改写为融合判断或设备状态。",
    "stream_status": "核对 E2 的相关告警段数。与本事件相关的告警不能代表全部回放告警。",
    "warning_status": "核对 E3 是否有窗口前预警，缺数据不能等同于没有预警。",
    "conflict_status": "只按 E4 和 evidence_gate.model_conflict 描述模型间是否存在冲突。",
    "inline_reference": "移除正文中无效的行内编号，保留已经核准的 citations。",
    "wrong_branch": "移除正文内错配的引用。离线、流式、提前预警分别对应 E1、E2、E3，仅可使用本轮允许的编号。",
    "unverified_event_assertion": "删除无法核对的检测陈述，优先使用 report_anchors 中与本题相关的短语。",
    "unsupported_assertion": "分句区分 E 类检测结果和 K 类一般解释，优先采用 report_anchors 和已引 knowledge_anchors，删除无依据的状态判断。",
    "knowledge_unsupported": "本轮可见 K 没有支持该关系的正文，请删除这项解释，仅保留已核实的事件事实或适用范围。",
    "knowledge_not_cited": "补齐 supporting_evidence_ids 中实际支持该关系的 K 引用并采用对应 knowledge_anchors，或删除该解释。返回完整报告。",
    "knowledge_reference_mismatch": "行内编号未指向该知识关系。移除错误行内标记，只用本轮实际引用的对应 K 的知识短语。",
    "unconfirmed_reference": "该编号没有本轮检索通过记录，重新按 allowed_evidence_ids 选择实际依据。",
    "unsupported_causality": "E 只能说明检测结果，K 只能说明一般知识。删除具体因果推断，可表述当前证据不足以确定设备故障根因。",
    "equipment_inference": "删除由一般知识推断出的本机具体状态，只保留对应 E 的检测结论和知识的适用范围。",
    "diagnosis_or_maintenance": "撤回对具体故障、根因、损坏、停机或维修的断言。可说明模型预警不能单独确认真实故障。",
    "sensor_scope": "当前测点与取得的描述或排名不一致，不得使用其他测点的证据。",
    "event_scope": "事件边界不一致，不得使用其他事件、风场或机组的证据。",
}


class ValidationError(LLMError):
    """只携带受控规则标识和位置。原始值不能写入错误、日志或后续提示。"""
    def __init__(self, code: str, stage: str, field: str, rule: str, *,
                 subrule=None, position=None, pattern=None):
        # 兼容 4B.1 捕获异常的调用者，新版日志、模型纠错及 CLI 使用规范错误码。
        super().__init__(code)
        if code=="unverified_fault_diagnosis":
            code="unsupported_fault_diagnosis"
        self.stage = stage
        self.position=position
        self.pattern=pattern or f"{stage}.{subrule or rule}"
        self.issue = dict(code=code,field=field,rule=rule,subrule=subrule or rule,
                          correction=REPAIRS.get(subrule or rule,HINTS[code]))
        self.verified_citations=None


def allowed_ids(s):
    return list(evidence(s))+list(knowledge(s))


def diagnostics(s,data,failure):
    """仅在显式调试时记录。位置按 JSON 解码后的原字段、从 0 开始的 Unicode 字符计。"""
    obj=data if isinstance(data,dict) else {}
    issue=failure.issue if failure else {}
    analysis=obj.get("analysis")
    value=obj.get(issue.get("field"))
    pos=failure.position if failure else None
    category=fragment=None
    if isinstance(value,str) and pos is not None and 0<=pos<len(value):
        ch=value[pos]
        category=unicodedata.category(ch)
        if sensitive(value) or INJECTION.search(value):
            fragment="[隐藏]"
        elif category.startswith(("P","Z","S","C")):
            # 不记录可重建值的邻近字符。换行或控制符也禁止直接写回终端。
            fragment=f"U+{ord(ch):04X} {unicodedata.name(ch,'CONTROL')}"
        elif _PRIVATE.search(value.replace("\n"," ").replace("\r"," ")):
            fragment="[隐藏]"
        elif category.startswith("N"):
            fragment="[数值]"
        else:
            tokens=("离线","流式","预警","冲突","人工复核","正常","异常","故障","损坏","停机","根因","维修","设备","ConvAE")
            fragment=next((k for k in tokens if value.startswith(k,pos)),"[文字]")
    return dict(analysis_length=len(analysis) if isinstance(analysis,str) else None,
                failed_rule=issue.get("rule"),failed_subrule=issue.get("subrule"),
                rejected_character_type=category,matched_pattern_id=failure.pattern if failure else None,
                rejected_position=pos,rejected_fragment=fragment,allowed_evidence_ids=allowed_ids(s),
                validation_stage=failure.stage if failure else "complete")


def _structured_correction(issue):
    """新协议没有 facts/analysis/citations。绝不把旧版的补丁格式发给结构化报告节点。"""
    if issue["code"] in {"missing_required_field","schema_mismatch"}:
        return "只返回 selected_event_evidence、knowledge_claims、evidence_relations、limitations、advice 五项。前四项为数组，知识项只含 ref 与 claim，建议为字符串。"
    if issue["field"]=="knowledge_claims":
        return "按 knowledge_choices 的同一 K 重新选取一条完整解释。仅用 ref 和 claim，不拼接、不追加结论。无选项时用空数组。"
    if issue["field"]=="selected_event_evidence":
        return "只选 available_event_ids 中的 E，包含 required_event_ids 和所选关系依赖的全部 E。"
    if issue["field"]=="advice":
        return "仅用一句“建议核对”或“建议比对”开头的中文建议，只写核对对象，删除结论、编号、数值和引用。"
    if issue["code"]=="fact_mismatch" or issue["rule"]=="fusion_scope":
        return "实际检测记录与本轮范围不一致。禁止自行补充、修改检测或融合结果。"
    return issue["correction"]


def _selection_correction(issue):
    names="selected_event_evidence、selected_knowledge_choices、evidence_relations、selected_limitations、selected_advice"
    if issue["rule"]=="uniqueItems":
        return "删除该字段重复的编号，保持其余正确选择。"
    if issue["rule"]=="missing_safeguard":
        return "同时保留 required_relations 和 required_limitations 中的每一个键。"
    if issue["code"] in {"missing_required_field","schema_mismatch"}:
        return "仅按 selection_schema 返回五个字符串数组，字段为"+names+"。不能写对象、正文或其他字段。"
    return {
        "selected_event_evidence":"选择 required_event_ids 和所选关系、建议依赖的 requires，不能跨事件补值。",
        "selected_knowledge_choices":"只能选择本次 knowledge_choices 的完整 KC 键，不能填 K、原文或旧编号。有选项时至少选一项。",
        "evidence_relations":"只选 relations 的键，保留 required_relations，并同时选择对应的 E。",
        "selected_limitations":"只选 limitations 的键且包含 required_limitations。",
        "selected_advice":"选一至两项 advice_choices 中的键，依赖的 E 也须选中。"
    }.get(issue["field"],issue["correction"])


def validation_record(s, call_index, failure=None, *, regenerate=False):
    """每个实际收到的报告单独记一次，不能用累计错误数组反推归属。"""
    mapping = {}
    for ref, hit in knowledge(s).items():
        cid = hit["chunk_id"]
        # 只记录本轮允许的知识编号，永不记录模型自行构造的标识或路径。
        mapping[ref] = cid if re.fullmatch(r"[\w.-]{1,90}#\d+",cid) and not sensitive(cid) else "[隐藏]"
    issue=dict(failure.issue) if failure else {}
    if failure and s.get("report_mode")=="structured":
        issue["correction"]=(_selection_correction(issue) if s.get("report_protocol")=="selection_v2"
                             else _structured_correction(issue))
    if s.get("report_protocol")=="selection_v2" and issue.get("rule") in {"catalog_mismatch","catalog_unavailable"}:
        issue["correction"]="核对审核清单、来源和版本，禁止使用当前知识或交给模型重写。"
    elif s.get("report_protocol")!="selection_v2" and (issue.get("code")=="invalid_citation" or issue.get("rule")=="knowledge_grounding"):
        issue.update(allowed_evidence_ids=allowed_ids(s))
    if issue.get("rule") in ("unsupported_causality","equipment_inference","diagnosis_or_maintenance","unsupported_assertion"):
        issue.update(event_evidence_ids=list(evidence(s)),knowledge_evidence_ids=list(knowledge(s)))
    record=dict(run_id=s["run_id"], llm_call_index=call_index, report_mode=s.get("report_mode","legacy"),
                validation_stage=failure.stage if failure else "complete",
                validation_passed=failure is None,
                validation_errors=[issue] if failure else [],
                rejected_fields=[failure.issue["field"]] if failure else [],
                fallback_reason=(issue["rule"] if issue.get("rule") in {"catalog_mismatch","catalog_unavailable"}
                                 else "invalid_answer" if failure and not regenerate else None),
                regeneration_reason=issue["code"] if failure and regenerate else None,
                knowledge_map=mapping)
    if regenerate and failure and failure.verified_citations is not None:
        record["verified_citations"]=failure.verified_citations
    return record


# 调试输出只提供报告字段的受限视图，永远不回显任意 JSON、请求、响应头或思考字段。
_PRIVATE = re.compile(r"(?i)secret|token|key\s*[:=]|cookie|credential|scada|sensor_\d|passphrase|"
                      r"个人|地址|手机|电话|邮箱|姓名|账号|身份证|住址|口令|密码|凭据|微信|私钥|"
                      r"\d{7,}|(?:\d+\.){3}\d+|[\r\n\t]|(?:\d+[，,; ]+){2}|[\\/]{2}|"
                      r"\b(?:[a-z0-9_-]{9,})\b")


def debug_view(s, data):
    """仅供当前 CLI 会话。非 JSON、未知字段、密钥、未核实事实和疑似数据行均不显示。"""
    if not isinstance(data, dict):
        return {"parse_result":"unavailable", "answer":"[无法安全解析，正文已隐藏]"}
    answer = {}
    for key in ("analysis","advice"):
        value = data.get(key)
        if not isinstance(value, str):
            continue
        text = re.sub(r"[\n\r\t]+"," ",unicodedata.normalize("NFKC",value))
        joined=re.sub(r"\s+","",text)
        if (len(text)>160 or sensitive(text) or sensitive(joined) or INJECTION.search(joined)
                or _PRIVATE.search(text) or _PRIVATE.search(joined)):
            answer[key] = "[已隐藏]"
        elif re.search(r"[^\u4e00-\u9fffA-Za-z0-9，。,.:、;!?（）()℃%×÷+*/= “”‘’「」《》【】\[\]—–…·-]",text):
            # 含未知符号时仅展示固定词表的相对顺序，具体字符由独立定位给出。
            terms=re.findall("离线|流式|模型|检测|结果|证据|预警|窗口|冲突|人工复核|复核|知识|建议|核对",text)
            answer[key]="…".join(terms[:16]) or "[已隐藏]"
        elif key=="analysis" and value in knowledge_text(s).values():
            # 只对与已审核上下文完全相同的短句保留原始公式，便于定位单位和标点。
            answer[key]=value
        else:
            # 只保留本轮受信任的来源号和模型名。英文串和数字可能是标识或数据。
            safe=set(allowed_ids(s))
            if "E3" in safe:
                safe.add("ConvAE")
            answer[key]=re.sub(r"[EK]\d+|[a-zA-Z]+|\d+(?:\.\d+)?",lambda m:m[0] if m[0] in safe else "…",text)
    refs = data.get("citations")
    if isinstance(refs,list):
        answer["citations"] = [ref if isinstance(ref,str) and re.fullmatch("[EK][0-9]{1,2}",ref)
                               else "[已隐藏]" for ref in refs[:32]]
    if isinstance(data.get("facts"),dict):
        answer["facts"] = {k:"一致" if type(data["facts"][k]) is type(v) and data["facts"][k]==v
                           else "不一致" for k,v in locks(s).items() if k in data["facts"]}
    types = {k:type(data[k]).__name__ for k in ("facts","citations","analysis","advice",
             "selected_knowledge_choices","selected_limitations","selected_advice",
             "selected_event_evidence","knowledge_claims","evidence_relations","limitations") if k in data}
    return dict(parse_result="object", field_types=types, answer=answer)
