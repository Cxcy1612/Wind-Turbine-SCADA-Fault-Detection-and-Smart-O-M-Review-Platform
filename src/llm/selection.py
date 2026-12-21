"""线上 Structured 只接受本轮选项 ID。所有进入正文的字符串由本地取证或受控目录提供。"""
import hashlib
import json
import re

from .answer_validator import check_event_scope
from .context import evidence, knowledge, knowledge_text, safe_document
from .knowledge_claims import supported_relations
from .schemas import check_report_structure, selection_schema
from .structured_report import report_options, assemble
from .validation import ValidationError
from ..knowledge.knowledge_repository import KnowledgeRepository


def fingerprint(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(",",":"))
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def evidence_seal(s):
    """仅本地使用。取证结束后的编号、机组、时间、数值、知识归属和正文不得被替换。"""
    return fingerprint([s.get("run_id"),s.get("session_id"),s.get("event_id"),s.get("farm_id"),
                        s.get("asset_id"),s.get("model_evidence"),s.get("sensor_evidence"),
                        s.get("time_gaps"),s.get("knowledge_evidence"),s.get("knowledge_sources"),
                        s.get("retrieval")])


def _catalog(s):
    """Gate 是必要条件。另核对当前正式库的正文、来源和元数据，防止同 ID 换文。
    术语关系从审核正文推导，其他资料只允许选定完整的审核原文，不能拼接截断句。
    """
    hits=knowledge(s)
    if not hits:
        return {}
    try:
        approved={c.chunk_id:c.as_card() for c in KnowledgeRepository().chunks}
    except (OSError,ValueError,KeyError,TypeError):
        raise ValidationError("invalid_citation","citations","selected_knowledge_choices","catalog_unavailable") from None
    rules=supported_relations(s)
    catalog={}
    for ref,text in knowledge_text(s).items():
        hit=hits[ref]
        cid=hit["chunk_id"]
        card=approved.get(cid)
        keys=("doc_id","content","source","source_type","source_url","farm_id","asset_id","sensor_id",
              "event_id","timestamp","available_at","scope")
        if not card or not safe_document(card) or any(hit.get(k)!=card.get(k) for k in keys):
            raise ValidationError("invalid_citation","citations","selected_knowledge_choices","catalog_mismatch")
        items=[(r.name,r.suggestion) for r in rules.get(ref,())]
        if not items and text.strip() and text==card["content"]:
            # 字典的竖线、英文测点和单位属于已核对的本地原文，不走 LLM 自由文本语法。
            items=[("sensor_definition" if card["source_type"]=="sensor" else "extract",text)]
        for kind,body in items:
            # 变更轮次、事件、来源或映射后，旧 KC 即使序号相同也不会指向新资料。
            scope=fingerprint([s.get("run_id"),s.get("session_id"),s.get("event_id"),ref,cid,kind,text])
            key=f"KC{len(catalog)+1}-{scope[:10]}"
            catalog[key]=dict(ref=ref,kind=kind,text=body)
    return catalog


def selection_options(s):
    opts=report_options(s,catalog=_catalog(s))
    ev=evidence(s)
    advice={}
    for name,refs,text in (
        ("check_model_windows",["E1","E3"],"建议比对离线窗口与预警回看期的覆盖范围。"),
        ("check_operation_log",["E6"],"建议核对独立启停日志和数据采集记录。"),
        ("check_sensor_series",["E5"],"建议比对相关测点的原始时序与相同工况记录。"),
        ("check_warning_history",["E3"],"建议核对回看期的预警记录和覆盖范围。"),
        ("check_stream",["E2"],"建议核对流式告警记录与事件窗口。"),
        ("check_signal",["E7"],"建议核对测点定义、单位和统计方式。"),
        ("check_event_records",["E0"],"建议核对事件窗口和独立运行记录。")):
        if set(refs)<=ev.keys():
            advice[name]=dict(requires=refs,text=text)
    if opts["knowledge_choices"]:
        advice["check_sources"]=dict(requires=[],text="建议核对所引资料的适用条件及测量前提。")
    opts.update(protocol="selection_v2",advice_choices=advice)
    return opts


def _normalize(data):
    """只处理首尾空白和单层展示括号。不得换编号、改大小写、补选或去重。"""
    if not isinstance(data,dict):
        return data
    def one(item):
        if not isinstance(item,str):
            return item
        value=item.strip(" \t\r\n\u3000")
        if re.fullmatch(r"\[[A-Za-z0-9_-]+\]|【[A-Za-z0-9_-]+】",value):
            return value[1:-1]
        return value
    return {k:[one(x) for x in v] if isinstance(v,list) else v for k,v in data.items()}


def validate_selection(s,raw,*,sent=None):
    """按本轮重新编译的枚举校验。只有已授权的本地字段进入渲染，模型不能传入正文。"""
    check_event_scope(s)
    if "evidence_seal" in s and s["evidence_seal"]!=evidence_seal(s):
        raise ValidationError("fact_mismatch","facts","selected_event_evidence","event_scope")
    opts=selection_options(s)
    if sent is not None and sent!=opts:
        raise ValidationError("invalid_citation","citations","selected_knowledge_choices","catalog_mismatch")
    data=_normalize(raw)
    schema=selection_schema(opts)
    try:
        check_report_structure(data,schema)
    except ValidationError as error:
        field=error.issue["field"]
        if error.issue["rule"] in {"enum","maxItems","minItems"}:
            if field in {"selected_event_evidence","selected_knowledge_choices"}:
                raise ValidationError("invalid_citation","citations",field,"selection_scope") from None
            rule="relation_scope" if field=="evidence_relations" else "unknown_option"
            raise ValidationError("unsupported_claim","semantics",field,rule) from None
        raise
    refs=set(data["selected_event_evidence"])
    if not set(opts["required_event_ids"])<=refs:
        raise ValidationError("invalid_citation","citations","selected_event_evidence","missing_event_reference")
    choices=[opts["knowledge_choices"][k] for k in data["selected_knowledge_choices"]]
    advice=[opts["advice_choices"][k] for k in data["selected_advice"]]
    if any(not set(a["requires"])<=refs for a in advice):
        raise ValidationError("invalid_citation","citations","selected_advice","advice_dependency")
    if not refs and not choices:
        raise ValidationError("invalid_citation","citations","report","empty_selection")
    local=dict(selected_event_evidence=sorted(refs),evidence_relations=data["evidence_relations"],
               limitations=data["selected_limitations"],advice=" ".join(a["text"] for a in advice),
               knowledge_claims=[dict(ref=c["ref"],claim=c["text"]) for c in choices])
    answer,ids,origin=assemble(s,local,opts,local_bindings=choices)
    origin.update(protocol=opts["protocol"],normalized=raw!=data,
                  selected_knowledge_choices=data["selected_knowledge_choices"],selected_advice=data["selected_advice"])
    return answer,ids,origin
