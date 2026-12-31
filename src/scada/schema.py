"""只有本地说明能证实的语义才进入统计。"""
from .readers import FIELDS, table, digest, timestamp

STATE_NAMES = {"0":"无功率限制", "1":"限功率", "2":"空转等待", "3":"服务", "4":"停机", "5":"其他"}
SCALE = "原数据尺度"
VERSION = "scada-m1.1"


def metadata(folder):
    farm = folder.name[-1]
    features, dictionary = table(folder/"feature_description.csv")
    events, meta = table(folder/"event_info.csv")
    doc = next((p for p in (folder.parent/"README.md", folder.parent/"README.txt") if p.is_file()), None)
    text = doc.read_text(encoding="utf-8-sig", errors="replace") if doc else ""
    # B、C 采用随附说明里的六个状态。A 的资产来源不同，缺独立状态表时仅列原码。
    states = (farm in ("B","C") and "status_type_id" in text and
              all(f"{i}: {label}" in text for i,label in enumerate(
                  ("Normal Operation","Derated Operation","Idling","Service","Downtime","Other"))))
    wind, power = FIELDS[farm]
    def confirmed(col, meaning, unit):
        rows = [r for r in features if r.get("sensor_name")==col[:-4]]
        return len(rows)==1 and rows[0].get("description")==meaning and rows[0].get("unit")==unit and (
            "average" in (rows[0].get("statistics_type") or ""))
    w = confirmed(wind, {"A":"Windspeed","B":"Wind speed","C":"Wind speed 1+2"}[farm], "m/s")
    p = confirmed(power, {"A":"Grid power","B":"Active power","C":"Active power HV grid"}[farm],"kW")
    mapping = {}
    for e in events:
        key = e.get("event_id")
        if key in mapping:
            mapping[key] = None
            continue
        try:
            mapping[key] = {k:timestamp(e[k]).isoformat() for k in ("event_start","event_end")}
        except (TypeError,ValueError,KeyError):
            mapping[key] = None
    return dict(farm_id=farm, dictionary=dictionary, event_table=meta,
                description=doc.name if doc else None, description_version=digest(text),
                status_verified=states, wind=wind, power=power, wind_verified=w, power_verified=p,
                wind_unit="m/s" if w else "单位未核实", power_unit=SCALE,
                ten_minute_period="10-minute average" in text), mapping
