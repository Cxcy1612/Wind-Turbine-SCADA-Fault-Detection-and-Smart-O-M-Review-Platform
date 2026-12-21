"""报告文字层的规范化、定位与证据匹配。所有匹配对本轮 E 编号的实际值生效。"""
from dataclasses import dataclass, field
from decimal import Decimal
import re
import unicodedata

from .context import sensitive, INJECTION
from .validation import ValidationError


# 全角标点转成半角后再检查。保留常用中文书名号、引号、破折号、数学符号。
_ALLOWED=re.compile(r"[一-鿿A-Za-z0-9%，。,.、;:()?!“”‘’《》「」『』—–…·×÷±‰=+*/℃°μΩ≤≥<>\-]")
_REF=re.compile(r"\[([EK]\d{1,2})\]|【([EK]\d{1,2})】|\(([EK]\d{1,2})\)")
# 仅给完整的测点语法保留下划线，后续仍要逐个核对 E5/E7。
_SENSOR=re.compile(r"(?<![a-zA-Z0-9_])(?:sensor|power|wind_speed|reactive_power)_[0-9]+(?:_(?:avg|std|max|min))?(?![a-zA-Z0-9_])")


@dataclass
class Line:
    field: str
    text: str
    # 与规范化文本一一对应，允许把折叠空白、兼容字符展开后的下标映射回原字符串。
    offsets: list[int]
    # 记录去掉行内编号后的位置以及原字段位置，避免有效编号被挪到另一个检测分支。
    citations: list[tuple[int,str,int]]=field(default_factory=list)
    raw: str=field(default="",repr=False)

    def check_reference(self, match, expected: str):
        for index,ref,original in self.citations:
            if match.start()<=index<=match.end() and ref!=expected:
                raise ValidationError("invalid_citation","citations",self.field,"wrong_branch",position=original)

    def error(self,code,rule,pos=None,stage="semantics",subrule=None):
        raw=self.offsets[pos] if pos is not None and 0<=pos<len(self.offsets) else None
        raise ValidationError(code,stage,self.field,rule,position=raw,subrule=subrule)


def prepare_line(field: str, raw: str, refs: set[str]) -> Line:
    """只消除呈现差异，绝不删除未知字符后再放行。只允许本轮已声明的行内来源。"""
    chars,offsets=[],[]
    for i,c in enumerate(raw):
        for char in unicodedata.normalize("NFKC",c):
            if char in " \r\n\t":
                continue
            chars.append(char)
            offsets.append(i)
    line=Line(field,"".join(chars),offsets,raw=raw)
    if sensitive(raw) or sensitive(line.text) or INJECTION.search(line.text):
        line.error("unsupported_claim","sensitive_or_instruction",stage="text")
    if not line.text:
        raise ValidationError("invalid_text_format","text",field,"text_format",subrule="empty",position=0)
    # 行内编号不算事件数值。校验后从语义分析文本中拿掉，避免在词语中插入引用逃逸检查。
    removed=set()
    for m in _REF.finditer(line.text):
        ref=next(x for x in m.groups() if x)
        if ref not in refs:
            line.error("invalid_citation","inline_reference",m.start(),"citations")
        line.citations.append((m.start()-len(removed),ref,line.offsets[m.start()]))
        removed.update(range(m.start(),m.end()))
    if removed:
        line.text="".join(c for i,c in enumerate(chars) if i not in removed)
        line.offsets=[v for i,v in enumerate(offsets) if i not in removed]
    if sensitive(line.text) or INJECTION.search(line.text):
        line.error("unsupported_claim","sensitive_or_instruction",stage="text")
    sensor_positions={i for m in _SENSOR.finditer(line.text) for i in range(m.start(),m.end())}
    for pos,char in enumerate(line.text):
        if char=="_" and pos in sensor_positions:
            continue
        if not _ALLOWED.fullmatch(char):
            if char in "[]【】":
                line.error("invalid_citation","inline_reference",pos,"citations")
            cat=unicodedata.category(char)
            reason={"Cf":"invisible","Cc":"control","Zl":"control","Zp":"control"}.get(cat,"unsupported_symbol")
            if char=="_":
                reason="underscore"
            line.error("invalid_text_format","text_format",pos,"text",reason)
    if sum(c.isalnum() for c in line.text)<4:
        line.error("invalid_text_format","text_format",0,"text","too_short")
    return line


# 数值须和具体指标、单位及当前来源同时匹配。只接受原值或与本地渲染精度一致的显示值。
_METRICS=(
    ("E1","mean_anomaly_probability",r"(?:离线(?:模型)?)?(?:模型)?平均异常概率(?:为|约为|为约|:)?",r"%",2),
    ("E1","anomaly_vote_fraction",r"(?:离线)?异常投票(?:比例|占比)?(?:为|:)?",r"%",2),
    ("E2","related_episode_count",r"(?:流式(?:检测|回放)?)?(?:相关告警|关联告警)(?:共|为|:)?",r"段",None),
    ("E2","related_episode_count",r"流式(?:检测|回放)?(?:发现|有|共|检测到)?",r"段相关告警",None),
    ("E3","earliest_lead_time_days",r"(?:ConvAE)?(?:最早)?提前(?:约|:)?",r"天",4),
    ("E3","total_pre_window_warning_hours",r"(?:ConvAE)?累计预警(?:时间|时长)?(?:为|:)?",r"小时",None),
)
_PATTERNS=[(ref,key,re.compile(prefix+r"(?P<n>\d+(?:\.\d+)?)"+unit,re.I),precision)
           for ref,key,prefix,unit,precision in _METRICS]
_NEGATED=re.compile(r"(?:并非|不是|否认|不代表|没有|未|不|无|非)$")
_SUBJECT=re.compile(r"(离线|流式|ConvAE|自编码器|融合|设备|机组)(?:模型)?(?:检测|预测|结果)?(?:的|:)?$",re.I)


def _mask(text,m):
    """核对过的原子陈述用同宽占位符隔开，防止下标漂移，避免跨片段拼出另一个结论。"""
    return text[:m.start()]+"■"*(m.end()-m.start())+text[m.end():]


# 编号只能位于明确的主语位置。右边界使用允许的句式，不能截取小数、比例、计量单位或更长编号。
_IDENTITY=re.compile(r"(?P<label>事件|Event|机组)(?P<id>[0-9]+)|(?P<asset>[0-9]+)号机组",re.I)
_START=re.compile(r"(?:^|[,。;、:!?(.])(?:对于|针对|关于|在|本次|当前)?$")
_END=re.compile(r"(?:的)?(?:离线|流式|ConvAE|模型|检测|多源|融合|存在多源|需要人工复核|预警|分析窗口)"
                r"|[,。;、:!?) ]|[.](?![0-9])|$")
_ERROR_VALUE=re.compile(r"(?:的)?平均重构误差(?:为|:)?(?P<n>[0-9]+(?:\.[0-9]+)?)(?=$|[,。;、!?)]|[.](?![0-9]))")


def _literal(line: Line, start: int, end: int) -> str:
    """取回规范化前的原子标识符，拒绝夹入空白、引用或兼容字符拼出的数字。"""
    return line.raw[line.offsets[start]:line.offsets[end-1]+1]


def check_identifiers(line: Line, text: str, ev: dict, state: dict) -> str:
    """只在分析字段消费已核准的编号。数值仍走各自的量纲校验，建议字段不接受编号。"""
    if line.field!="analysis":
        return text
    e0=ev.get("E0",{})
    window=e0.get("analysis_window") or {}
    scoped=(bool(window.get("start") and window.get("end"))
            and all(e0.get(k) is not None and str(e0[k])==str(state.get(k))
                    for k in ("event_id","asset_id","farm_id"))
            and state.get("event_evidence_run",state.get("run_id"))==state.get("run_id"))
    for m in _IDENTITY.finditer(text):
        event=m["label"] is not None and m["label"]!="机组"
        key="event_id" if event else "asset_id"
        group="id" if m["id"] is not None else "asset"
        start,end=m.span(group)
        raw=_literal(line,start,end)
        if (not scoped or m[group]!=str(e0.get(key)) or not re.fullmatch(r"[0-9]+|[０-９]+",raw)
                or not _START.search(text[:m.start()]) or not _END.match(text[m.end():])):
            line.error("unsupported_number",key+"_scope",start,"grounding")
        line.check_reference(m,"E0")
        # 编号本身不算作对结论的支持，后续的事件判断和数字仍需独立核对。
        text=text[:m.start()]+" "*len(m[0])+text[m.end():]
    ranks={h["feature"]:h for h in ev.get("E5",[])}
    for m in _SENSOR.finditer(text):
        name=m[0]
        source="E5" if name in ranks and scoped else "E7" if name==state.get("sensor") and "E7" in ev else None
        if (not source or _literal(line,*m.span())!=name or
                not re.search(r"(?:^|[,。;、:!?（(])(?:测点|传感器)?$",text[:m.start()])):
            line.error("unsupported_number","sensor_scope",m.start(),"grounding")
        line.check_reference(m,source)
        value=_ERROR_VALUE.match(text,m.end())
        end=m.end()
        if value:
            real=ranks.get(name,{}).get("mean_reconstruction_error")
            if source!="E5" or real is None or Decimal(value["n"]) not in (Decimal(str(real)),Decimal(f"{real:.5f}")):
                line.error("unsupported_number","reconstruction_error",value.start("n"),"grounding")
            line.check_reference(value,"E5")
            end=value.end()
        elif not re.match(r"(?:的)?(?:测点|记录|物理含义|测量记录)|[,。;、!?) ]|$",text[end:]):
            line.error("unsupported_number","sensor_scope",m.start(),"grounding")
        text=text[:m.start()]+("■" if value else " ")*(end-m.start())+text[end:]
    return text


def check_metrics(line: Line, ev: dict, text: str | None=None) -> str:
    if text is None:
        text=line.text
    if line.field!="analysis":
        return text
    for ref,key,pattern,precision in _PATTERNS:
        for m in pattern.finditer(text):
            line.check_reference(m,ref)
            source=ev.get(ref,{})
            value=source.get(key)
            if ref=="E3" and not (source.get("evidence_available") and source.get("pre_window_warning_detected")):
                value=None
            allowed=set()
            if value is not None:
                exact=Decimal(str(value))
                if ref=="E1":
                    exact*=100
                allowed.add(exact)
                if precision is not None:
                    shown=f"{value:.2%}"[:-1] if ref=="E1" else f"{value:.4f}"
                    allowed.add(Decimal(shown))
            # 数字和单位都相同也不允许移植到另一分支，例如把预警提前量写成流式指标。
            prefix=text[:m.start()]
            subject=_SUBJECT.search(prefix)
            if subject and {"离线":"E1","流式":"E2","convae":"E3","自编码器":"E3"}.get(subject[1].lower())!=ref:
                line.error("unsupported_number","metric_source",m.start("n"),"grounding",key)
            # 量词必须完整结束，不能只吃掉“19.38%天”或“6小时伏”的合法前缀。
            if not re.match(r"$|[,。;、!?）)」”]|[.](?![0-9])",text[m.end():]):
                line.error("unsupported_number","metric_unit",m.start("n"),"grounding")
            if Decimal(m["n"]) not in allowed or _NEGATED.search(prefix):
                line.error("unsupported_number","metric_value",m.start("n"),"grounding",key)
            text=_mask(text,m)
    return text


_OFFLINE=re.compile(r"离线(?:模型)?(?:预测|检测|判定|判断|结果|结论|分类|窗口){0,3}(?:显示|给出|判定为|为|呈|:)?(?:[“「])?(正常|异常)")
_STREAM=re.compile(r"流式(?:模型)?(?:检测|回放|监测|告警|结果|窗口){0,3}(?:中|:)?"
                   r"(未发现|未检测到|未检出|未出现|未触发|没有发现|没有|无|发现|检出|检测到|出现|存在|有|触发)"
                   r"(?:与本事件|与事件)?(?:相关|关联)(?:的)?(?:告警|报警)")
# 以分句为单位识别主体、回看期、极性、对象。不能把“流式检测存在提前预警”
# 或“并非存在提前预警”的后半段截取成一条独立的 E3 事实。
_WARNING=re.compile(
    r"(?:^|(?<=[,。;、.!?—]))(?:但(?:是)?|而|然而|同时|不过)?(?:该事件|本事件)?"
    r"(?P<model>(?:ConvAE|卷积自编码器|自编码器)(?:模型)?|预警模型)?"
    r"(?P<period>在?(?:(?:当前|分析)?窗口前|回看期内))?(?:检测结果|结果|则|却|:)?"
    r"(?P<verb>未发现|未见|未检测到|未检出|未出现|未发出|未产生|未提示|未触发|没有发现|没有|不存在|无|"
    r"已有|已发出|曾发出|已产生|已|给出|发出|产生|存在|发现|检出|检测到|出现|有|提示|触发|显示|提供了)"
    r"(?:了)?(?P<early>窗口前|提前|早期)?预警(?:记录)?(?=$|[,。;、.!?—）)」”])",re.I)
_CONFLICT=re.compile(r"(?:多源|多模型|各模型|不同模型|模型间|检测|模型|各路|不同来源的)(?:检测)?(?:证据|结果|判断|信号)?"
                     r"(?:之间|间)?(不存在|没有|无|存在|出现|有|相互|发生)?(?:明显)?(?:冲突|分歧|矛盾)")
_CONTRAST=re.compile(r"(?:长期预警|提前预警|预警)(?:与|和)(?:当前|完整)?窗口(?:判断|判定|结果)(?:存在差异|不一致|有差异)")
_OTHER_SCOPE=re.compile(r"(?:上轮|上次|其他|另一个|另一|历史|此前)(?:的)?(?:事件|机组|风机|窗口)|"
                        r"(?:在|于)?(?:当前窗口内|窗口后|窗口结束后)|(?:流式|离线)(?:模型|检测|判断)?[,、]$")
_UNSUPPORTED=re.compile(r"离线.{0,8}(?:正常|异常)|(?:流式|相关).{0,14}(?:告警|报警)|"
                        r"(?:未|没有|并非|无|不|存在|检出|发出|发现|检测到|出现|产生|提示|有|触发|显示|已)"
                        r"(?:了|过|任何|见)?(?:窗口前|提前|早期)?预警|(?:提前|早期|窗口前)预警(?:不存在|存在|为真|为假|没有|未)|"
                        r"(?:没有|不存在|无|不|不存在任何|存在|出现|发生)(?:明显)?冲突|长期预警|持续预警|"
                        r"(?:结论|预测|检测结果|判断)(?:为|是)?(?:正常|异常)|"
                        r"(?:结果|证据|模型|结论)(?:完全|相互|均)?一致|连续停运")


def check_event_phrases(line: Line, text: str, ev: dict, conflict: bool) -> str:
    """只放行与具体证据相符的局部陈述。其余文本仍进入通用语义和诊断检查。"""
    if line.field!="analysis":
        return text
    for pattern,ref,rule in ((_OFFLINE,"E1","offline_status"),(_STREAM,"E2","stream_status"),
                             (_WARNING,"E3","warning_status"),(_CONFLICT,"E4","conflict_status"),
                             (_CONTRAST,"E4","conflict_status")):
        for m in pattern.finditer(text):
            line.check_reference(m,ref)
            source=ev.get(ref,{})
            if pattern is _OFFLINE:
                ok=source.get("final_status")=={"正常":"normal","异常":"anomaly"}[m[1]]
            elif pattern is _STREAM:
                count=source.get("related_episode_count")
                ok=count is not None and (count==0)==m[1].startswith(("未","无","没有"))
            elif pattern is _WARNING:
                positive=not m["verb"].startswith(("未","无","没有","不"))
                # 无主体且无回看期限定的“有预警”无法区分流式告警和 ConvAE。
                ok=(bool(m["model"] or m["period"] or m["early"]) and bool(ev.get("E0"))
                    and source.get("evidence_available") is True
                    and source.get("pre_window_warning_detected") is positive)
                topic=re.split(r"[。;.!?]",text[:m.start()])[-1]
                if _OTHER_SCOPE.search(topic):
                    ok=False
                if (m["model"]=="预警模型" and not (m["period"] or m["early"])
                        and ev.get("E2",{}).get("related_episode_count")):
                    # 两种时序信号都出现时，泛称“预警模型”需要补足窗口或明确模型。
                    ok=False
            elif pattern is _CONFLICT:
                ok=bool(source) and conflict==(m[1] not in ("无","没有","不存在"))
            else:
                early=ev.get("E3",{})
                ok=bool(source) and conflict and early.get("evidence_available") and early.get("pre_window_warning_detected")
            if not ok or _NEGATED.search(text[:m.start()]):
                line.error("unsupported_claim",rule,m.start())
            text=_mask(text,m)
    # 未完整匹配的时态、否定、其他主体都不能因 E3 为真而自动通过。
    if m:=_UNSUPPORTED.search(text):
        line.error("unsupported_claim","unverified_event_assertion",m.start())
    if m:=re.search(r"(?:窗口前|提前|早期)预警|ConvAE预警",text,re.I):
        early=ev.get("E3",{})
        if not (early.get("evidence_available") and early.get("pre_window_warning_detected")):
            line.error("unsupported_claim","warning_status",m.start())
    # 英文型号只在该次工具实际提供 E3 时可用于讨论时窗、比较及预警依据。
    if "E3" in ev:
        text=re.sub("ConvAE",lambda m:"■"*len(m[0]),text,flags=re.I)
    return text
