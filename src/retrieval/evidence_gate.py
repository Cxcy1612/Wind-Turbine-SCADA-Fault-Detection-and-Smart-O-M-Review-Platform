"""知识是否可引用和模型是否冲突分别记录。这里不计算或覆盖任何 Fusion 字段。"""
import re

from ..knowledge.schemas import normalize_id, parse_time
from .bm25 import tokenize
from .router import sensor_ids, HISTORY, MISSING
from .terms import analyze, compatible, CONCEPTS, contains


def check_windows(payload, scope):
    """M4 曲线证据门。匿名时间轴不沿用历史故障案例的跨机组规则。"""
    from ..scada.readers import digest, timestamp
    from datetime import timedelta
    from math import isfinite
    try:
        q, cards = payload["query"], payload["matches"]
        if (scope != payload["scope"] or len(cards)>5 or len(cards)!=payload["counts"]["returned"]
                or digest([scope,q,cards]) != payload["frozen"] or q["end"]!=scope["t"]):
            return False
        n=scope["hours"]*6
        step=timedelta(minutes=10)
        occupied=set()
        previous=-1
        for k,c in enumerate([q,*cards]):
            start=timestamp(c["start"])
            end=timestamp(c["end"])
            i=c["index"]
            if (i<0 or timestamp(scope["axis"])+i*step!=start or end-start!=(n-1)*step or
                    c["evidence_id"]!=("W"+str(k) if k else "Q")):
                return False
            for channel in (["power","wind"] if scope["channels"]=="both" else ["power"]):
                y=c[channel]["values"]
                if len(y)!=n or (cards and not all(isfinite(v) for v in y)):
                    return False
            if not k:
                continue
            if (i%(n+6) or i in occupied or end+6*step>=timestamp(q["start"])
                    or end+step!=timestamp(c["follow_start"]) or end+6*step!=timestamp(c["follow_end"])
                    or not all(isfinite(c[key]) and c[key]>=0 for key in ["score","distance","dtw"])
                    or c["score"]<previous):
                return False
            occupied.add(i)
            previous=c["score"]
        return True
    except (KeyError,TypeError,ValueError,OverflowError):
        return False


def in_scope(hit: dict, event: dict | None, as_of: str | None = None) -> bool:
    """对排序后的记录再检查一次边界。历史复核允许未注明日期的通用资料。"""
    historical = hit.get("source_type") == "historical_case"
    if historical and not event:
        return False
    if not historical and hit.get("event_id") is not None:
        return False
    try:
        if event:
            farm, asset = event["farm_id"], normalize_id(event["asset_id"])
            if historical:
                if (hit.get("farm_id") != farm or not hit.get("timestamp")
                        or normalize_id(hit.get("asset_id")) == asset
                        or normalize_id(hit.get("event_id")) == normalize_id(event["event_id"])):
                    return False
            elif (hit.get("farm_id") not in (None, farm)
                  or hit.get("asset_id") not in (None, asset)):
                return False
        if as_of and (hit.get("scope") != "time_verified" or not hit.get("available_at")):
            return False
        for cutoff in (as_of, event["analysis_window"]["start"] if event else None):
            if cutoff:
                end = parse_time(cutoff)
                if hit.get("timestamp") and parse_time(hit["timestamp"]) >= end:
                    return False
                if hit.get("available_at") and parse_time(hit["available_at"]) > end:
                    return False
    except (TypeError, ValueError, KeyError):
        return False
    return True


def check_knowledge(question: str, hits: list[dict], kind: str, allowed: set[str], *,
                    event: dict | None = None, as_of: str | None = None,
                    min_cosine: float = .55) -> dict:
    """只接受本次审核集合中的候选。无术语交集时要求额外语义支持。"""
    ids = sensor_ids(question)
    expanded, physical = analyze(question)
    compounds = [g for g in CONCEPTS if " " in g[0] and any(contains(question.lower(), t) for t in g)]
    words = set(tokenize(expanded)) - {"的是", "怎么", "是否", "什么", "是什", "需要", "为何"}
    accepted, rejected, reasons = [], [], []
    if kind == "out_of_domain":
        reasons.append("未识别风电运维领域意图")
    if not hits:
        reasons.append("无可用匹配资料")
    if event:
        for key, pattern in (("asset_id", r"(?:机组|asset)[ _#-]*(\d+)"),
                             ("asset_id", r"(\d+)\s*号(?:机组|风机)"),
                             ("event_id", r"(?:事件|event)[ _#-]*(\d+)")):
            if any(normalize_id(v) != normalize_id(event[key]) for v in re.findall(pattern, question, re.I)):
                reasons.append("问题编号与复核事件或机组不一致")
    blocked = bool(reasons)
    for h in hits:
        cid = h["chunk_id"]
        reason = ""
        if cid not in allowed:
            reason = "未通过本次审核或权限过滤"
        elif not in_scope(h, event, as_of):
            reason = "适用范围、时间或事件隔离不符"
        elif blocked:
            reason = reasons[0]
        elif HISTORY.search(question) and h["source_type"] != "historical_case":
            reason = "通用资料不能充当历史故障案例"
        elif MISSING.search(question) and h["source_type"] != "manual":
            reason = "缺少设备专用资料或运行记录，通用知识无法证明该结论"
        elif ids and h.get("sensor_id") not in ids:
            reason = "传感器编号不符"
        elif h["source_type"] == "sensor" and not compatible(h.get("sensor_id"), physical):
            reason = "测点相别、位置或物理量不匹配"
        else:
            body = " ".join([h.get("title", ""), h["content"], *h.get("keywords", [])])
            dense = h.get("dense_score")
            # RRF、BM25 和 cross-encoder 的分值量纲不同，绝不共用余弦阈值。
            if h["source_type"] == "sensor" and not ids and compounds and not physical.intersection(
                    {"rms voltage", "rms current"}) and not any(
                    contains(body.lower(), t) for g in compounds for t in g):
                reason = "单测点描述无法解释完整概念"
            elif not ids and not words.intersection(tokenize(body)) and (dense is None or dense < min_cosine):
                reason = "缺少术语重叠及足够语义支持"
        if reason:
            rejected.append(dict(chunk_id=cid, reason=reason))
        else:
            accepted.append(cid)
    if ids and not ids <= {h.get("sensor_id") for h in hits if h["chunk_id"] in accepted}:
        reasons.append("指定的传感器未全部匹配")
        rejected.extend(dict(chunk_id=c, reason=reasons[-1]) for c in accepted)
        accepted.clear()
    if not accepted:
        reasons.extend(r["reason"] for r in rejected)
    status = "sufficient" if accepted else "insufficient_evidence"
    if kind == "out_of_domain":
        status = "out_of_domain"
    return dict(status=status, knowledge_status=status, accepted_evidence=accepted,
                rejected_evidence=rejected, reasons=list(dict.fromkeys(reasons)),
                requires_human_review=status == "insufficient_evidence")


def with_model(gate: dict, evidence: dict, gaps: list[dict], question: str) -> dict:
    """间断影响运行连续性判断，模型冲突单独展示，不影响独立术语查询的充分性。"""
    fusion = evidence["fusion_result"]
    conflict = "conflict" in fusion["three_source_relationship"]
    gap_risk = bool(gaps) and (any(g["inside_interval"] for g in gaps)
                              or bool(re.search("间断|停机|缺测|连续", question)))
    status, reasons = gate["status"], list(gate["reasons"])
    if gap_risk:
        reasons.append("存在采样间断，不能仅凭缺测推断停机")
    if conflict:
        reasons.append("原融合记录存在多源证据冲突")
    if status == "sufficient" and re.search("故障|复核|异常|停机|间断|预警|告警|冲突|证据", question):
        if gap_risk:
            status = "insufficient_evidence"
        elif conflict:
            status = "conflicting_evidence"
    return dict(gate, status=status, reasons=reasons, model_conflict=conflict, gap_risk=gap_risk,
                model_status=fusion["integrated_final_status"],
                requires_human_review=gate["requires_human_review"] or conflict or gap_risk
                or fusion["integrated_final_status"] == "review_required")


def check_m5(result, scope):
    """只接收同文件同版本的测量分箱或有标识的独立实验。"""
    from ..scada.profiles import TOOLS
    from ..scada.readers import digest
    if result.get("scope")!=scope or scope.get("tool")!=TOOLS.get(scope["mode"]):
        return False
    prefix="P" if scope["mode"]=="profiles" else "V"
    if result.get("evidence_id")!=f"{prefix}-{scope['dataset_id']}-{digest(scope)[:10]}":
        return False
    if result.get("seal")!=digest({k:v for k,v in result.items() if k not in ("_blobs","seal")}):
        return False
    if prefix=="P":
        return (scope["farm_id"] in ("B","C") and scope["scale"]=="state0_file_p95"
                and scope["wind_unit"]=="m/s" and result["fields"]["status"]["verified"]
                and sum(b["raw"]["n"] for b in result["bins"])==result["counts"]["valid"])
    return (result.get("is_estimated") is True and result["fields"]["target"]["verified"]
            and set(result["features"]) <= {"power","wind","ambient","rotor","vibration"}
            and set(result["experiments"])=={"scatter","hour","day","channel"}
            and "hold" not in result["experiments"]["channel"]["metrics"])


def check_review(r,scope):
    """校验本轮文件、依赖闭包及证据摘要。文本只接收审核后的片段编号。"""
    from ..scada.readers import digest
    from ..scada.orchestrator import NAMES
    data=r.get("evidence",{})
    names=scope["plan"]["tools"]
    return (r.get("scope")==scope and set(data)==set(names) and len(names)==len(set(names))
        and set(names)<=set(NAMES)-{"render_report"}
        and all(isinstance(v,dict) for v in data.values())
        and r.get("seal")==digest([scope,data])
        and [a["tool"] for a in r["trace"]]==[n for layer in scope["plan"]["layers"] for n in layer]
        and all(a["evidence_ids"]==[scope["dataset_id"]+"/"+a["tool"]] for a in r["trace"]))

