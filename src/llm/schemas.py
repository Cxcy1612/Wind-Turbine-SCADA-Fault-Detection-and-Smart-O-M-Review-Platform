"""计划、终止动作、报告的结构约束。函数调用参数另由 Phase 4A ToolSpec 校验。"""
import json
import re
from dataclasses import dataclass
from ..agent.tool_registry import obj
from jsonschema import Draft202012Validator
from .base import decode, LLMError
from .validation import ValidationError

INTENTS = ("event_overview","event_analysis","fault_explanation","early_warning_analysis",
           "sensor_analysis","knowledge_query","historical_case_query","evidence_conflict",
           "data_quality_query","out_of_domain","unknown")
SHORT = {"type":"string","minLength":1,"maxLength":160}
LIST = {"type":"array","maxItems":12,"items":SHORT}
PLAN = obj(dict(intent={"enum":list(INTENTS)},task_goal=SHORT,required_evidence=LIST,
                proposed_tools=LIST,needs_clarification={"type":"boolean"},missing_parameters=LIST,
                completion_conditions=LIST),strict=True)
DECISION = obj(dict(action={"enum":["finish","replan","clarify"]}),strict=True)
REPORT = obj(dict(facts={"type":"object"},citations={"type":"array","items":SHORT,"uniqueItems":True,
                  "maxItems":32},analysis=SHORT,advice=SHORT),strict=True)
# 先检查结构和类型，再核验事实、引用，最后检查正文长度。这样超长、空串也能仅修复文本。
_REPORT_STRUCTURE=dict(REPORT,properties=dict(REPORT["properties"],analysis={"type":"string"},advice={"type":"string"}))
_CHOICES=dict(LIST,uniqueItems=True)
STRUCTURED_REPORT=obj(dict(
    selected_event_evidence=_CHOICES,
    knowledge_claims=dict(_CHOICES,items=obj(dict(ref=SHORT,claim=SHORT),strict=True)),
    evidence_relations=_CHOICES,limitations=_CHOICES,advice=SHORT),strict=True)


def selection_schema(options):
    """与请求使用同一份动态枚举。空集合用 maxItems=0，避免产生无效的空 enum。"""
    def ids(keys,minimum=0,maximum=12):
        values=list(keys)
        return dict(type="array",uniqueItems=True,minItems=minimum,maxItems=min(maximum,len(values)),
                    items=dict(type="string",enum=values) if values else False)
    return obj(dict(
        selected_event_evidence=ids(options["available_event_ids"],len(options["required_event_ids"])),
        selected_knowledge_choices=ids(options["knowledge_choices"],int(bool(options["knowledge_choices"]))),
        evidence_relations=ids(options["relations"],len(options["required_relations"])),
        selected_limitations=ids(options["limitations"],len(options["required_limitations"])),
        selected_advice=ids(options["advice_choices"],1,2)),strict=True)


@dataclass(frozen=True)
class Decision:
    """不携带任意模型文本。只有经校验的 action 能作为结构化控制信号。"""
    kind: str
    action: str | None = None
    error: str | None = None
    rule: str | None = None
    offset: int | None = None


_FENCE = re.compile(r"^\x60{3}(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*\x60{3}$",re.I|re.S)


def _json_body(content: str) -> str:
    """只为结构化输出解除完整的一层围栏，工具 arguments 始终使用原始严格解码器。"""
    text=content.strip()
    if "\x60\x60\x60" not in text:
        return text
    block=_FENCE.fullmatch(text)
    if not block or "\x60\x60\x60" in block[1]:
        raise ValueError("invalid_fence")
    return block[1].strip()


def parse_decision(content) -> Decision:
    """只解析非工具消息。整段匹配单个围栏，绝不从解释文字或多个对象中挑选指令。"""
    if content is None or (isinstance(content,str) and not content.strip()):
        return Decision("empty",error="empty_content",rule="content_required")
    if not isinstance(content,str):
        return Decision("invalid",error="schema_mismatch",rule="content_type")
    text=content.strip()
    kind="json"
    if "\x60\x60\x60" in text:
        try:
            text=_json_body(text)
        except ValueError:
            return Decision("invalid",error="invalid_fence",rule="single_json_block_only")
        kind="markdown_json"
        if not text:
            return Decision(kind,error="empty_content",rule="empty_block")
    elif (not re.search(r'[{}\[\]\x60]',re.sub(r"\[[EK]\d{1,2}\]","",text)) and not text.startswith(('"',"'"))
          and not re.match(r'(?i)^(?:action|tool_calls?|finish|replan|clarify)\b',text)
          and not re.fullmatch(r"(?:true|false|null|NaN|Infinity|-?[\d.eE+-]+)",text)
          and re.search(r"[\u4e00-\u9fffA-Za-z]",text)):
        # 自然语言没有控制权。图节点会独立判定已验证证据是否满足本轮请求。
        return Decision("natural_language")
    try:
        data=decode(text)
    except json.JSONDecodeError as error:
        return Decision(kind,error="invalid_json",rule="syntax",offset=error.pos)
    except (ValueError,TypeError,RecursionError) as error:
        if str(error)=="object_required":
            return Decision(kind,error="schema_mismatch",rule="object_required")
        rule="duplicate_key" if str(error)=="duplicate_key" else "invalid_value"
        return Decision(kind,error="invalid_json",rule=rule)
    if "action" not in data:
        return Decision(kind,error="missing_action",rule="action_required")
    if set(data)!={"action"}:
        return Decision(kind,error="schema_mismatch",rule="additional_properties")
    if not isinstance(data["action"],str):
        return Decision(kind,error="schema_mismatch",rule="action_type")
    if not Draft202012Validator(DECISION).is_valid(data):
        return Decision(kind,error="invalid_action",rule="action_enum")
    return Decision(kind,action=data["action"])


def parse_report(msg: dict) -> dict:
    """单独处理报告，区分 JSON 语法、重复键与已解析对象的结构问题。"""
    if msg.get("tool_calls"):
        raise ValidationError("schema_mismatch","schema","report","unexpected_tool_calls")
    if not isinstance(msg.get("content"),str):
        raise ValidationError("invalid_json","json","report","missing_content")
    try:
        return decode(_json_body(msg["content"]))
    except (ValueError,TypeError,RecursionError) as error:
        if str(error)=="object_required":
            raise ValidationError("schema_mismatch","schema","report","object_required") from None
        rule="duplicate_key" if str(error)=="duplicate_key" else "malformed_json"
        raise ValidationError("invalid_json","json","report",rule) from None


def check_text_size(field: str, text: str) -> None:
    limit=SHORT["maxLength"]
    if not SHORT["minLength"]<=len(text)<=limit:
        long=len(text)>limit
        raise ValidationError("invalid_text_format","text",field,"text_format",
                              subrule="too_long" if long else "empty",position=limit if long else 0,
                              pattern="format.maxLength" if long else "format.minLength")


def check_report_structure(data: dict, schema: dict=_REPORT_STRUCTURE) -> None:
    """只报告已知路径与校验关键字，不转发 jsonschema 异常中包含的原始数据。"""
    if isinstance(data,dict):
        for field in schema["required"]:
            if field not in data:
                raise ValidationError("missing_required_field","schema",field,"required")
    error=next(Draft202012Validator(schema).iter_errors(data),None)
    if error is not None:
        path=list(error.absolute_path)
        field=path[0] if path and path[0] in schema["properties"] else "report"
        raise ValidationError("schema_mismatch","schema",field,error.validator)


def check_report(data: dict) -> None:
    check_report_structure(data)
    for field in ("analysis","advice"):
        check_text_size(field,data[field])


def structured(msg, schema):
    if schema is DECISION:
        if msg.get("tool_calls"):
            raise LLMError("unexpected_tool_calls")
        decision=parse_decision(msg.get("content"))
        if not decision.action:
            raise LLMError(decision.error or "not_control_json")
        return {"action":decision.action}
    if schema is REPORT:
        data=parse_report(msg)
        check_report(data)
        return data
    try:
        if msg.get("tool_calls") or not isinstance(msg.get("content"),str):
            raise ValueError
        data=decode(_json_body(msg["content"]))
        if not Draft202012Validator(schema).is_valid(data):
            raise ValueError
        return data
    except (ValueError,TypeError,KeyError,RecursionError):
        raise LLMError("invalid_json") from None
