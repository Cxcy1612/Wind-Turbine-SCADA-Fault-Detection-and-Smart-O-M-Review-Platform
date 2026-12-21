"""只对用户原话路由。禁止用事件附加词把域外问题变成风电问题。"""
import re
from dataclasses import dataclass

from .terms import analyze

SENSOR = re.compile(r"((?:sensor|wind_speed|reactive_power|power)_\d+)(?:_(?:avg|std|min|max))?", re.I)
MODES = ("auto", "exact", "bm25", "dense", "hybrid", "hybrid_rerank")
DOMAIN = re.compile(
    r"风电|风场|风机|机组|风速|风向|风力|功率|电网|电压|电流|测点|传感器|信号|温度|温升|轴承|齿轮|油压|"
    r"变流|转子|叶片|偏航|液压|变桨|冷却|振动|机舱|变压|预警|告警|报警|重构|漂移|停机|发电|复核|"
    r"自编码|异常|缺测|时间戳|连续为零|零值|数据间断|标准差|均方根|有效值|误报|离线检测|流式检测|"
    r"电池|压力|故障|工况|漏报|间断|事件\s*\d+|三相|负序|正序|相角|维护|检修|"
    r"\b(?:scada|rms|vuf|convae|autoencoder|turbine|power|voltage|current|bearing|temperature|"
    r"wind|sensor|reconstruction|drift|standstill|anomaly|generator|gearbox|event|shutdown|warning)\b", re.I)
HISTORY = re.compile(r"历史案例|历史故障|相似案例|以往案例|过往故障|historical cases?|similar cases?", re.I)
MISSING = re.compile(r"维修|更换|拆装|扭矩|力矩|备件|料号|手册|检修步骤|维修工单|停机吗|证明.*停机|"
                     r"确认.*根因|确定.*根因|确切.*原因|故障概率|repair|torque|spare part|manual", re.I)
MULTI = re.compile(r"复核|冲突|综合|对比|比较|区分|结合|为什么|离线|告警|预警|多源|同时|异常证据|why|compare", re.I)


@dataclass(frozen=True)
class Route:
    query_type: str
    selected_strategy: str
    routing_reason: str


def sensor_ids(text: str) -> set[str]:
    return {m.group(1).lower() for m in re.finditer(
        r"(?<![a-z0-9_])" + SENSOR.pattern + r"(?![a-z0-9_])", text, re.I)}


def route(text: str, mode: str = "auto", allow_rerank: bool = True) -> Route:
    if mode not in MODES:
        raise ValueError("未知检索策略")
    rewritten, physical = analyze(text)
    if HISTORY.search(text):
        decision = Route("historical", "hybrid", "仅检索通过审核并满足事件边界的历史案例")
    elif MISSING.search(text):
        decision = Route("insufficient", "bm25", "需手册、维修记录或独立运行证据")
    elif sensor_ids(text):
        decision = Route("exact_sensor", "exact", "按基础信号编号精确查表")
    elif not text.strip():
        decision = Route("insufficient", "bm25", "问题为空")
    elif not DOMAIN.search(text) and rewritten == text:
        decision = Route("out_of_domain", "abstain", "未识别风电运维术语")
    elif MULTI.search(text):
        decision = Route("multi_source", "hybrid_rerank" if allow_rerank else "hybrid", "需综合多来源证据")
    elif physical and re.search(r"[\u4e00-\u9fff]", text) and len(physical) == 1 and len(text) > 12:
        decision = Route("cross_language", "dense", "单物理量的自然语言长问句，优先语义匹配")
    elif (physical and re.search(r"[\u4e00-\u9fff]", text)) or (
            rewritten != text and re.search("[a-zA-Z]", text)):
        decision = Route("cross_language", "hybrid" if rewritten != text else "dense", "中英物理量或跨语言术语")
    else:
        decision = Route("simple", "bm25", "领域短语优先关键词匹配")
    if mode == "auto":
        return decision
    return Route(decision.query_type, mode, "手动指定策略")


def weights(kind: str) -> tuple[float, float]:
    """预设启发式，未使用测试集拟合。"""
    if kind in {"cross_language", "multi_source", "historical"}:
        return (1., 2.)
    return (2., 1.)
