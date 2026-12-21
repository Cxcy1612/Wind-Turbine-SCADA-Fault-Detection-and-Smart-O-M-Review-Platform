"""领域短语仅能由本轮可见资料授权。对整条关系做受限改写，不按关键词相似度放行。"""
from dataclasses import dataclass
import re
import unicodedata

from .context import knowledge, knowledge_text
from .report_text import Line
from .validation import ValidationError


@dataclass(frozen=True)
class Relation:
    """原文必须同时说明对象、关系和限定程度，正文也只能表达同一强度的结论。"""
    name: str
    source: re.Pattern
    claim: re.Pattern
    suggestion: str


# 以完整分句为单位，不能从“不能用作异常线索”中截取肯定关系。
_PUNCT=r",，、。.;；:：!?！？\n"
_ERROR=(r"(?:(?:模型|自编码器)(?:的)?)?重构(?:误差|偏差|残差)|"
        r"(?:观测值|实测值)(?:与|和)(?:模型)?重构值(?:之间|间)?的(?:偏差|差异|差值)")
_HINT=(r"(?:仅|只)?(?:可(?:以)?(?:被)?|能)?(?:作为|用作|当作|视作|看作|视为|用来作为|作|是)"
       r"(?:一种|一个)?(?:潜在|可能的)?异常(?:的)?(?:线索|提示)")
_ALERT=r"(?:模型)?预警(?:与|和)(?:已确认的|确认的|已证实的)故障(?:是|属于)(?:两类|不同的|不同类型的)证据"
_RELATIONS=(
    Relation("reconstruction_clue",
             re.compile(rf"(?:{_ERROR}){_HINT}"),
             re.compile(rf"(?:{_ERROR}){_HINT}"),
             "重构误差可用作异常线索"),
    Relation("warning_distinction",re.compile(_ALERT),
             re.compile(rf"{_ALERT}|(?:模型)?预警(?:并)?(?:不等于|不代表|不能等同于)(?:已确认的|已证实的)?(?:设备|真实)?故障"),
             "模型预警不等于已确认的故障"),
)
_CLAUSE=re.compile(rf"[^{_PUNCT}]+")
_PREFIX=re.compile(r"^(?:一般而言|通常|一般来说|从原理上看|此外|其中|另|但|而)?(?:从知识库可知)?")


def supported_relations(s) -> dict[str, list[Relation]]:
    """与发送给模型的 320 字内容完全一致。专用测点、历史案例不能提供通用语义授权。"""
    hits=knowledge(s)
    result={}
    for ref,text in knowledge_text(s).items():
        hit=hits[ref]
        if hit.get("source_type")!="general" or hit.get("sensor_id") or hit.get("event_id"):
            continue
        # 被截断的末句可能缺少限定语，不据该残句建立语义依据。
        parts=re.split(rf"[{_PUNCT}]",unicodedata.normalize("NFKC",text))
        if len(hit["content"])>len(text):
            parts=parts[:-1]
        clauses=[re.sub(r"\s+","",p).strip("“”「」") for p in parts]
        matches=[rule for rule in _RELATIONS if any(rule.source.fullmatch(c) for c in clauses)]
        if matches:
            result[ref]=matches
    return result


def knowledge_anchors(s, refs=None) -> dict[str, list[str]]:
    """角色为知识边界提示。编号随当前检索顺序变化，不能替代原文或事实锁。"""
    return {ref:[rule.suggestion for rule in rules] for ref,rules in supported_relations(s).items()
            if refs is None or ref in refs}


def check_knowledge_phrases(line: Line, relations: dict[str,list[Relation]], cited: set[str]) -> str:
    """仅屏蔽有对应引用的完整知识分句。其他分句仍交给所有事件、因果及故障规则。"""
    text=line.text
    if line.field!="analysis":
        return text
    for part in _CLAUSE.finditer(line.text):
        body=_PREFIX.sub("",part[0]).strip("“”「」")
        for rule in _RELATIONS:
            if not rule.claim.fullmatch(body):
                continue
            available=[k for k,rules in relations.items() if rule in rules]
            valid=set(available)&cited
            # 末句句号后紧贴的引用仍属于末句。中间的前置引用归下一句。
            end=len(text) if not text[part.end():].strip("。.!?;") else part.end()
            inline=[(ref,raw) for pos,ref,raw in line.citations if part.start()<=pos<=end]
            wrong=next((raw for ref,raw in inline if ref not in valid),None)
            if not valid or wrong is not None:
                subrule=("knowledge_unsupported" if not available else
                         "knowledge_not_cited" if not valid else "knowledge_reference_mismatch")
                pos=part.start()+part[0].find(body)
                error=ValidationError("invalid_citation" if wrong is not None else "unsupported_claim",
                                      "semantics",line.field,"knowledge_grounding",subrule=subrule,
                                      position=wrong if wrong is not None else line.offsets[pos])
                error.issue.update(relation=rule.name,supporting_evidence_ids=available)
                raise error
            # 等长占位保持调试偏移。全角、空白和引用的原始位置由 Line 维护。
            text=text[:part.start()]+"■"*len(part[0])+text[part.end():]
            break
    return text
