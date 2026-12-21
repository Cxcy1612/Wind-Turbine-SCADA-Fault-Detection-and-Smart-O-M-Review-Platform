"""依据 C 场描述表建立物理词典。限定词只作用于测点，不能靠术语推断故障。"""
import csv
import re
import unicodedata
from functools import lru_cache

from ..paths import FARM_C

# 同一行才是同义表达。英文显式检查词界，防止 active 落入 reactive。
PHYSICAL = (
    ("phase 1", "第一相", "第1相"), ("phase 2", "第二相", "第2相"),
    ("phase 3", "第三相", "第3相"), ("hv grid", "高压电网", "高压侧电网"),
    ("rms voltage", "电压有效值", "均方根电压", "有效值电压"),
    ("rms current", "电流有效值", "均方根电流"),
    ("active power", "有功功率"), ("reactive power", "无功功率"),
    ("voltage", "电压"), ("current", "电流"), ("pressure", "压力"),
    ("temperature", "温度", "temp."), ("wind speed", "风速"),
    ("gearbox", "齿轮箱"), ("nacelle", "机舱"), ("generator", "发电机"),
    ("converter", "变流器"), ("hub", "轮毂"), ("battery", "电池"),
    ("bearing", "轴承"), ("rotor speed", "转子转速"), ("hydraulic", "液压"),
    ("cooling water", "冷却水"), ("vibration", "振动"),
    ("transformer", "变压器"), ("oil", "油液"), ("ambient temperature", "环境温度"),
    ("inlet", "入口"), ("outlet", "出口"), ("longitudinal", "纵向"),
    ("transverse", "横向"), ("stator", "定子"), ("winding", "绕组"),
    ("yaw", "偏航"), ("motor", "电机"), ("pump", "泵"),
    ("axis 1", "轴1"), ("axis 2", "轴2"), ("axis 3", "轴3"),
    ("inlet 1", "入口温度1"), ("inlet 2", "入口温度2"),
    ("outlet 1", "出口温度1"), ("outlet 2", "出口温度2"),
)
CONCEPTS = (
    ("voltage unbalance", "电压不平衡", "voltage imbalance", "三相不平衡", "vuf"),
    ("reconstruction error", "重构误差", "重构残差", "重构偏差"),
    ("standard deviation", "标准差", "离散程度"), ("sensor drift", "传感器漂移", "测点漂移"),
    ("autoencoder", "自编码器", "convae"), ("missing data", "缺测", "缺失值"),
    ("anomaly", "异常"), ("false positive", "误报"), ("standstill", "停机"),
    ("early warning", "提前预警"), ("root mean square", "均方根", "rms", "有效值"),
)


def contains(text: str, term: str) -> bool:
    if term.isascii():
        return bool(re.search(r"(?<![a-z0-9_])" + re.escape(term) + r"(?![a-z0-9_])", text))
    return term in text


@lru_cache(maxsize=1)
def dictionary() -> dict[str, frozenset[str]]:
    """读取实际英文说明。缺少原表时保留已解析的 Phase 2 字典作为后备。"""
    path = FARM_C / "feature_description.csv"
    if path.is_file():
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = {r["sensor_name"].strip(): r["description"].strip()
                    for r in csv.DictReader(f, delimiter=";")}
    else:
        from ..knowledge.loaders import load_sensors
        rows = {d.sensor_id: d.title for d in load_sensors()}
    return {key: frozenset(group[0] for group in PHYSICAL
                           if any(contains(title.lower(), t) for t in group))
            for key, title in rows.items()}


def analyze(text: str) -> tuple[str, set[str]]:
    """保留原问题，再添加命中的同义词。相别、量纲、位置等约束供两路共享。"""
    q = unicodedata.normalize("NFKC", text).lower()
    groups = [g for g in PHYSICAL + CONCEPTS if any(contains(q, t) for t in g)]
    # “发电机”包含“电机”两字，但 Generator 与 Motor 在原表中是不同部件。
    if "发电机" in q and "电机" not in q.replace("发电机", "") and not contains(q, "motor"):
        groups = [g for g in groups if g[0] != "motor"]
    extra = [term for g in groups for term in g if not contains(q, term)]
    return " ".join([text, *extra]), {g[0] for g in groups if g in PHYSICAL}


def compatible(sensor: str, required: set[str]) -> bool:
    """多个相别按并集处理，其他限定取交集，宁缺勿将其他设备当作同一测点。"""
    if not required:
        return True
    terms = dictionary().get(sensor, frozenset())
    phases = {t for t in required if t.startswith("phase ")}
    return (not phases or bool(phases & terms)) and required - phases <= terms
