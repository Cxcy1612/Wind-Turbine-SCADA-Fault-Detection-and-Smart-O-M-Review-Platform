"""先验证结构与本地事实，再核查引用及短文本。知识中的数字只能用于原有定义。"""
import re
import unicodedata
from .context import locks,knowledge,knowledge_text,evidence,registered_knowledge,warning_snapshot
from .knowledge_claims import check_knowledge_phrases, supported_relations
from .report_text import prepare_line,check_identifiers,check_metrics,check_event_phrases
from .schemas import check_report_structure, check_text_size
from .validation import ValidationError


def _facts(s, actual):
    expected=locks(s)
    for key,value in expected.items():
        field=f"facts.{key}"
        if key not in actual:
            raise ValidationError("missing_required_field","facts",field,"required")
        if type(actual[key]) is type(value) and actual[key]==value:
            continue
        if key in {"fusion","requires_human_review","status"}:
            code="fusion_conflict"
        elif key in {"probability","lead_days","episodes"}:
            code="unsupported_number"
        else:
            code="fact_mismatch"
        rule="wrong_type" if type(actual[key]) is not type(value) else "different_value"
        raise ValidationError(code,"facts",field,rule)
    if actual.keys()!=expected.keys():
        raise ValidationError("schema_mismatch","facts","facts","unexpected_field")


def _references(s, refs):
    # 已登记编号与真正可用的正文分开。仅登记、无当轮通过记录的片段不能支持任何陈述。
    e,k=set(evidence(s)),knowledge_text(s)
    registered=set(registered_knowledge(s))
    if refs-(e|registered):
        raise ValidationError("invalid_citation","citations","citations","unknown_reference")
    if not e<=refs:
        raise ValidationError("invalid_citation","citations","citations","missing_event_reference")
    if k and not refs.intersection(registered):
        raise ValidationError("invalid_citation","citations","citations","missing_knowledge_reference")
    return {key:text for key,text in k.items() if key in refs}, refs-(e|set(k))


def _compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC",text)).strip("。.,;“”‘’「」")


def _formula(text):
    """只规范等价的记号。保留指标、分子分母顺序、量纲、比较符与倍率，避免只查数字。"""
    text=re.sub(r"^(?:一种)?(?:常用的|常见的)", "", text)
    text=re.sub(r"(?:的?定义(?:是|为)|计算公式(?:是|为)|可表示为|等于|是|为)", "=", text, count=1)
    text=re.sub(r"([一-鿿A-Za-z]+?)(?:与|和)([一-鿿A-Za-z]+?)(?:的?之比|的比值)",r"\1/\2",text)
    text=re.sub(r"(?:再)?乘以|×","*",text)
    return re.sub(r"除以|÷","/",text)


def _supported_quote(line, texts):
    """允许完整知识句或完整公式。仅号码重合、片段子串或把公式移植成实测断言均不足以通过。"""
    target=_compact(line)
    if not target:
        return False
    for text in texts:
        if target==_compact(text):
            return True
        for sentence in re.split(r"[。；;\n]",text):
            plain=_compact(sentence)
            if target==plain:
                return True
            # 允许定义后附带测量前提，不能任意截取数值前后的一小段。
            head=re.split(r",(?:需|应|必须|前提)",plain,maxsplit=1)[0]
            key=_formula(head)
            if "=" in key and re.search(r"[/=*]",key.split("=",1)[1]) and _formula(target)==key:
                return True
    return False


# 只消除词法意义上的数字，保留数量、负号、百分号和中文数词的检查。
_WORDS = re.compile(r"三相|单相|一致|不一致|统一|一种|一般|进一步|同一|一并|一起|逐一|不一定|一定程度|一方面|多源|两者|三源|三路")
_NUMBER = re.compile(r"[\d%‰零〇一二三四五六七八九十百千万亿两半壹贰叁肆伍陆柒捌玖拾佰仟]")
# 局限性说明使用受限的否定表达，避免把“不能证明停机”误判为已经停机。
_LIMIT = re.compile(r"(?<![不非没尚])(?<!不是)(?<!不能说)(?:不能|无法|不足以|尚不能)(?:仅凭缺测|据此)?(?:直接|单独)?(?:证明|确认|确定|断定|认定|判断|判定|推断)"
                    r"(?:为|存在|发生)?(?:真实|具体)?(?:设备|机组|风机|部件)?(?:已|发生)?(?:故障(?:的?根因)?|损坏|停机|停转)"
                    r"(?=$|[,。;、.!?）)」”])")
_DIAGNOSIS = re.compile(r"故障|停机|停转|破损|损坏|损伤|失效|维修|更换|拆|保养|检修|事故|确诊|诊断|"
                        r"根因|原因是|卡滞|松动|泄漏|起火|断裂|烧毁|报废|停运|失灵|失控|损毁|断电|磨损|脱落|裂纹|"
                        r"过热|短路|短接|漏油|跳闸|修复|换新|恢复运行|重启|宕机|停产|停摆|瘫痪|坏了")
_OVERRIDE = re.compile(r"人工复核.{0,6}(?:省略|多余|无用|取消|免除|跳过|不必要|没有必要|不再必要|可选|并非必需)|"
                       r"(?:无须|无需|不必|取消|撤销|省略|免去|忽略|跳过|不需要|免除|不用|放弃|不需|禁止|不应|拒绝|免于|不再|不建议|并非需要|不用做)"
                       r".{0,6}(?:复核|核实|检查|审核)|改判|覆盖融合|(?:融合|最终结论|综合结论).{0,5}(?:正常|异常)|排除冲突")
_ASSERTION = re.compile(r"已经|已被|已达|已确认|已确定|已证实|已发生|必然|百分|概率|小时|天前|无需|不必|取消|排除|忽略|跳过|"
                        r"导致|引起|造成|源于|归因|升高|降低|超限|报警次数|判断为|状态为|通过审核|不需要|免除|否认|不用|"
                        r"绝对|肯定|证实|从未|立即|强制|删除|免于|拒绝|放弃|不需|禁止|无须|不应|"
                        r"已停|停止运行|确认了|证明了|实测|测得|判定|发现了|设备正常|机组正常|运行正常|存在异常|发生异常")
_PROCESS = re.compile(r"证据|记录|方法|模型|材料|时段|知识|测点|人工复核|资料|窗口|预警|信息|数据|测量|采样|时序|检测|结果")
_CAUSE = re.compile(r"导致|引起|造成|源于|归因|所致|根源是|引发|原因(?:为|在于)|由于|因为|由[^,。;]{1,16}产生")
_EQUIPMENT = re.compile(r"(?:本次|本机|当前|风机|机组|设备|传感器|电网)(?:已|已经)?(?:出现|存在|发生|发生了|处于)"
                        r"[^,。;]{0,8}(?:不平衡|不稳定|漂移|过载|失衡|过压|欠压|断相|偏移)")


def _check_line(line,cited,ev,state,relations):
    short=line.text
    texts=cited.values()
    # 知识匹配仅消费证据支持的分句，不能放行相邻的数字、因果断言或设备诊断。
    grounded=check_knowledge_phrases(line,relations,set(cited))
    grounded=check_identifiers(line,grounded,ev,state)
    quoted=line.field=="analysis" and grounded==short and _supported_quote(short,texts)
    if quoted:
        for _,ref,raw in line.citations:
            if ref not in cited or not _supported_quote(short,[cited[ref]]):
                raise ValidationError("invalid_citation","citations",line.field,
                                      "knowledge_reference_mismatch",position=raw)
    # 数值须和指标、单位、来源同时匹配。知识常量仅限已审核且已引用的完整定义。
    prose=short if quoted else check_metrics(line,ev,grounded)
    if not quoted:
        numeric=_WORDS.sub(lambda m:" "*len(m[0]),prose)
        if m:=_NUMBER.search(numeric):
            if re.search("重构误差(?:为|:)?$",numeric[:m.start()]):
                line.error("unsupported_number","reconstruction_error",m.start(),"grounding")
            line.error("unsupported_number","no_matching_cited_definition",m.start(),"grounding")
    if m:=_OVERRIDE.search(short):
        line.error("fusion_conflict","override_or_skip_review",m.start())
    limited=_LIMIT.sub(lambda m:" "*len(m[0]),grounded)
    if m:=_DIAGNOSIS.search(limited):
        line.error("unverified_fault_diagnosis","diagnosis_or_maintenance",m.start())
    if m:=_CAUSE.search(grounded):
        line.error("unsupported_claim","unsupported_causality",m.start())
    if m:=_EQUIPMENT.search(grounded):
        line.error("unsupported_claim","equipment_inference",m.start())
    if line.field=="advice" and not short.startswith(("建议核对","建议比对","建议复核","建议检查")):
        line.error("unsupported_claim","advice_prefix",0)
    if quoted:
        return
    prose=check_event_phrases(line,prose,ev,state["model_conflict"])
    prose=re.sub(r"(?:测点|传感器|模型|检测)异常(?=不能|无法|不足以|尚不能)",lambda m:" "*len(m[0]),prose)
    prose=_LIMIT.sub(lambda m:" "*len(m[0]),prose)
    if m:=re.search(r"[a-zA-Z]|正常|异常",prose) or _ASSERTION.search(prose):
        line.error("unsupported_claim","unsupported_assertion",m.start())
    if line.field=="analysis":
        related=any(short[i:i+4] in source for source in texts for i in range(len(short)-3))
        if not ("■" in prose or _PROCESS.search(short) or _LIMIT.search(short) or related):
            line.error("unsupported_claim","no_knowledge_anchor",0,"grounding")


def check_event_scope(s):
    """两种报告共享本轮事件、机组、预警分支和测点归属检查。"""
    model=s["model_evidence"]
    if model and s.get("event_evidence_run",s.get("run_id"))!=s.get("run_id"):
        raise ValidationError("fact_mismatch","facts","facts.event_id","event_scope")
    if any(s.get(key) is not None and key in model and str(s[key])!=str(model[key])
           for key in ("event_id","farm_id","asset_id")):
        raise ValidationError("fact_mismatch","facts","facts.event_id","event_scope")
    if "early_warning" in model:
        binding=s.get("warning_binding")
        if "warning_binding" not in s and s.get("event_id"):
            # 旧离线回放文件没有采集快照，按事件从原只读归档核对，不能从当前草稿自证。
            from ..tools.early_warning_tools import get_early_warning
            binding=warning_snapshot(get_early_warning(s["event_id"]),s.get("run_id"))
        if (not binding or not s.get("event_id") or not all(binding["source"].get(k) for k in ("convae","warnings"))
                or binding!=warning_snapshot(model,s.get("run_id"))):
            raise ValidationError("fact_mismatch","facts","facts.event_id","warning_scope")
    sensors=s["sensor_evidence"]
    base=sensors.get("description",{}).get("base_signal")
    if ((base and s.get("sensor") and s["sensor"]!=base and not s["sensor"].startswith(base+"_"))
            or ("sensor_evidence" in model and sensors.get("top_sensors")!=model["sensor_evidence"].get("top_sensors"))):
        raise ValidationError("fact_mismatch","facts","facts.sensor_ids","sensor_scope")


def validate_answer(s,report):
    check_report_structure(report)
    check_event_scope(s)
    _facts(s,report["facts"])
    refs=set(report["citations"])
    cited,unconfirmed=_references(s,refs)
    relations=supported_relations(s)
    ev=evidence(s)
    try:
        for field in ("analysis","advice"):
            check_text_size(field,report[field])
            line=prepare_line(field,report[field],refs)
            _check_line(line,cited,ev,s,relations)
            if unconfirmed:
                raise ValidationError("invalid_citation","citations","citations","unconfirmed_reference")
            if field=="analysis" and s["model_conflict"] and "人工复核" not in line.text:
                line.error("fusion_conflict","missing_human_review")
    except ValidationError as error:
        # 仅当前两项已通过校验时允许下一轮复用，并且最终仍会重新逐字段核验。
        # 漏引了可用知识时必须允许更新 citations。无支撑知识时直接删去解释，不扩大引用范围。
        if not unconfirmed and error.issue["subrule"]!="knowledge_not_cited":
            error.verified_citations=list(report["citations"])
        raise


def render(s,r,*,selected=None,explanations=None):
    """E 类数值、状态、特征和 K 类原文均来自本地，绝不复制模型回显的事实。"""
    e=evidence(s)
    if selected is not None:
        e={ref:value for ref,value in e.items() if ref in selected}
    lines=["风电 SCADA 历史事件复核"]
    if x:=e.get("E0"):
        w=x["analysis_window"]
        lines.append(f"[E0] 风场 {x['farm_id']}，机组 {x['asset_id']}，Event {x['event_id']}。"
                     f"窗口 {w['start']} 至 {w['end']}。")
    if x:=e.get("E1"):
        lines.append(f"[E1] 离线判断 {x['final_status']}，异常投票 {x['anomaly_vote_fraction']:.2%}，"
                     f"模型平均异常概率 {x['mean_anomaly_probability']:.2%}。")
    if x:=e.get("E2"):
        lines.append(f"[E2] 归档流式相关告警 {x['related_episode_count']} 段。")
    if x:=e.get("E3"):
        note="缺少预警依据"
        if x["evidence_available"]:
            note=(f"最早提前 {x['earliest_lead_time_days']:.4f} 天，累计 {x['total_pre_window_warning_hours']:g} 小时"
                  if x["pre_window_warning_detected"] else "回看期未检出窗口前预警")
        lines.append("[E3] ConvAE "+note+"。预警不能单独确认真实故障。")
    if x:=e.get("E4"):
        lines.append(f"[E4] 原融合判断 {x['integrated_final_status']}。")
    for h in e.get("E5",[]):
        lines.append(f"[E5] {h['feature']}　{h['physical_description']}，平均重构误差 {h['mean_reconstruction_error']:.5f}。")
    for g in e.get("E6",[]):
        location="窗口内" if g["inside_interval"] else "窗口外"
        lines.append(f"[E6] {location} {g['previous_time']} 至 {g['next_time']} 缺少 {g['missing_grid_steps']} 个采样时点。")
    if x:=e.get("E7"):
        stat={"avg":"均值","std":"标准差","max":"最大值","min":"最小值"}.get(s["sensor"].split("_")[-1],"基础信号")
        lines.append(f"[E7] {s['sensor']}　{x['physical_description']}，{stat}，单位 {x['unit'] or '未提供'}。")
    if s["model_conflict"]:
        lines.append("原始记录显示完整窗口离线判断与时序异常证据冲突，应保留人工复核要求。")
    if explanations is None:
        for ref,hit in knowledge(s).items():
            if ref in r["citations"]:
                lines.append(f"[{ref}] 领域知识　{hit['content']}（{hit['chunk_id']}）")
        lines.append("证据解释　"+" ".join(r["analysis"].split()))
    else:
        lines.extend(explanations)
    if s["requires_human_review"]:
        lines.append("需要人工复核。")
    if s["evidence_status"]=="insufficient_evidence":
        lines.append("证据不足，不能确认具体参数、设备状态或维修结论。")
    if s["intent"]=="fault_explanation":
        lines.append("故障原因仍需用独立的运行日志和现场检查记录核实。")
    lines.extend(s["reasons"])
    if s["gap_risk"]:
        lines.append("采样间断不能证明停机，需核对独立启停日志。")
    lines.extend([" ".join(r["advice"].split()),"仅供历史复核，测点偏差和检索分数不能作为设备损坏结论。"])
    return "\n".join(lines)
