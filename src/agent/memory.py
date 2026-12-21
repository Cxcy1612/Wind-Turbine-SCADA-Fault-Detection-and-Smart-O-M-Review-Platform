"""只使用同一 thread 的已验证实体指代，不以猜测补齐缺失信息。"""
import re
import unicodedata
from ..evidence.validators import identifier, EvidenceError
from ..retrieval.router import SENSOR
from .state import AgentState

EVENT = re.compile(r"(?:event|事件)[\s_#号-]*(\d+)|(\d+)\s*号事件", re.I)
FEATURE = re.compile(r"(?<![a-z0-9_])" + SENSOR.pattern + r"(?![a-z0-9_])", re.I)
REFER = re.compile(r"这个(?:传感器|测点)|该(?:传感器|测点)|它的物理|此测点|这个信号")


def parse_request(s: AgentState) -> dict:
    q = " ".join(unicodedata.normalize("NFKC",s["user_query"]).split())
    # 只有上轮明确请求补充事件编号时，才将独立数字当作事件号。
    pending = s.get("memory",{}).get("pending_question")
    if pending and re.fullmatch(r"(?i)(?:event|事件)?\s*[0-9]{1,18}[。.]?",q):
        q = pending + " Event " + re.search(r"[0-9]+",q).group()
    try:
        ids = {identifier(a or b) for a,b in EVENT.findall(q)}
        if s["event_id"] is not None:
            ids.add(identifier(s["event_id"]))
        sensors = {m.group().lower() for m in FEATURE.finditer(q)}
        if len(ids)>1 or len(sensors)>1:
            raise ValueError
    except (EvidenceError, ValueError):
        return dict(event_id=None, clarification="请明确一个有效事件编号和至多一个传感器编号。")
    return dict(user_query=q, event_id=next(iter(ids), None), explicit_event=bool(ids),
                sensor=next(iter(sensors), None))


def resolve_context(s: AgentState) -> dict:
    if s["clarification"]:
        return {}
    memory = s.get("memory", {})
    event = s["event_id"] or memory.get("event_id")
    sensor = s["sensor"]
    if not sensor and REFER.search(s["user_query"]):
        if event == memory.get("event_id"):
            sensor = memory.get("sensor")
        if not sensor:
            return dict(event_id=event, clarification="请明确所指传感器的编号。")
    return dict(event_id=event, sensor=sensor)


def remember(s: AgentState) -> dict:
    """只保存确认过的实体。查错事件后不要把后续指代回退到更早事件。"""
    old = s.get("memory", {})
    if s["missing_event"]:
        return {"pending_question":s["user_query"]}
    if s["clarification"] and not s["event_id"]:
        return {}
    event = s["model_evidence"].get("event_id")
    if s["explicit_event"] and event != s["event_id"]:
        return {}
    if not event:
        event = old.get("event_id")
    sensor = old.get("sensor") if old.get("event_id")==event else None
    if s["sensor"]:
        sensor = s["sensor"] if s["sensor_evidence"].get("description") else None
    elif s["sensor_evidence"].get("top_sensors"):
        sensor = s["sensor_evidence"]["top_sensors"][0]["feature"]
    return dict(event_id=event, sensor=sensor)
