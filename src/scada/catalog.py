"""清点本地原始文件与独立归档。目录标识符是唯一可供接口使用的文件引用。"""
from collections import Counter
from datetime import datetime, timedelta
import csv
import json
import os
from threading import RLock
from uuid import uuid4

from ..paths import PROJECT, CARE_ROOT
from .schema import metadata, VERSION
from .readers import CACHE, digest, identity, project_file, read_projection, timestamp
from .history import History, TOOLS, ERRORS, archive_paths
from .quality import inspect, iso
from .analysis import calculate, DEFAULT

MISSING="MISSING_RAW"
SCAN="data/raw/CARE_To_Compare/Wind Farm {A,B,C}/datasets/*.csv"
STATUS={"time":"时间轴未核实","missing":"缺少独立归档","ok":"时间轴已核实"}


def _measure(base, cache):
    token=digest([base,VERSION,vars(DEFAULT)])
    location=cache/("quality-"+token+".json")
    if location.is_file():
        return json.loads(location.read_text(encoding="utf-8"))
    rows=read_projection(base,cache)
    info=inspect(base,rows,base["schema"])
    info["end"]=iso(timestamp(base["last"])+timedelta(seconds=info["step_seconds"]))
    split=info["splits"].get("evaluation")
    info["default_start"]=split["start"] if split else base["start"]
    info["default_end"]=split["end"] if split else info["end"]
    if info["power_ready"]:
        outcome,_=calculate({**base,**info},rows,info["default_start"],info["default_end"])
        info["default_comparable"]=outcome["counts"]["comparable"]
        if outcome["values"]["relative_gap"] is None:
            info["power_ready"]=False
            info["reason_codes"].append("NO_COMPARABLE_POINTS")
    tmp=cache/uuid4().hex
    tmp.write_text(json.dumps(info),encoding="utf-8")
    os.replace(tmp,location)
    return info


class Catalog:
    def __init__(self, root=PROJECT, cache=CACHE):
        self.root=root
        self.data=root/CARE_ROOT.relative_to(PROJECT)
        self.cache=cache
        self.lock=RLock()
        self.signature=None
        self._stamps={}
        self.warm=False

    def sources(self):
        for name in ("README.md","README.txt"):
            yield self.data/name
        for farm in "CBA":
            path=self.data/("Wind Farm "+farm)
            yield path/"event_info.csv"
            yield path/"feature_description.csv"
            yield from sorted((path/"datasets").glob("*.csv"))
        yield from archive_paths(self.root)

    def current_dataset(self, uid):
        """批量计算只依赖目标原件、字段字典、事件表和本地说明，避免每个文件遍历其它场站。"""
        with self.lock:
            d = getattr(self, "data_by_id", {}).get(uid)
            if d:
                folder = self.data/("Wind Farm "+d["farm_id"])
                paths = (self.data/"README.md", self.data/"README.txt", folder/"feature_description.csv",
                         folder/"event_info.csv", folder/"datasets"/(uid.split("-")[1]+".csv"))
                if all(self._stamps.get(p) == identity(p) for p in paths):
                    return d
            return self.scan().data_by_id.get(uid)

    def scan(self, refresh=False):
        with self.lock:
            stamps={p:identity(p) for p in self.sources()}
            sig=digest(list(stamps.values()))
            self.warm=self.signature==sig and not refresh
            if self.warm:
                return self
            history=History(self.root)
            archives={k:history.record(k) for k in history.keys}
            data,errors,farms={},[],[]
            for farm in "CBA":
                folder=self.data/("Wind Farm "+farm)
                schema,events=metadata(folder)
                files=sorted((folder/"datasets").glob("*.csv"),
                             key=lambda p:(0,int(p.stem)) if p.stem.isdigit() else (1,p.stem))
                absent=[name for name in ("feature_description.csv","event_info.csv") if not (folder/name).is_file()]
                if not files:
                    absent.append("datasets/*.csv")
                farms.append(dict(**schema,scanned=len(files),missing=absent,
                                  missing_files=sorted(k for k in events if k and k.isdigit() and
                                                       k not in {p.stem for p in files})))
                for file in files:
                    key=file.stem
                    if not (key.isascii() and key.isdigit() and len(key)<=18):
                        errors.append(dict(farm_id=farm,reason="INVALID_DATASET_ID"))
                        continue
                    uid=f"{farm}-{key}"
                    try:
                        raw=project_file(file,farm,self.cache,refresh)
                        meta=events.get(key)
                        item=dict(**raw,farm_id=farm,dataset_id=uid,event_id=key if meta else None,
                                  schema=schema,event_start=None,event_end=None)
                        item.update(meta or {})
                        item.update(_measure(item,self.cache))
                        item["availability"]="available" if item["power_ready"] else "partial"
                        # M3 只判断功率、时间轴和字典。具体起点资格由独立盲回放复核。
                        from .forecast import plan_for
                        item["capabilities"]=dict(raw=True,power=item["power_ready"],forecast_enabled=not plan_for(item)["reason"],
                                                   forecast_input=item["forecast_data"],status=item["status_verified"])
                        item["data_version"]=digest([raw["raw_version"],meta,schema])
                        record=archives.get(key) if farm=="C" else None
                        verified=history.aligned(item,record)
                        item.update(archive_key=key if record else None,
                                    archive_version=record and record["version"], aligned=verified,
                                    alignment=STATUS["ok" if verified else "time" if record else "missing"],
                                    alignment_code=None if verified else "TIME_UNVERIFIED" if record else "MISSING_ARCHIVE")
                        item["capabilities"]["archive_aligned"]=verified
                        data[uid]=item
                    except (*ERRORS,csv.Error,EOFError) as e:
                        reason=str(e) if str(e) in {"INVALID_HEADER","UNKNOWN_STEP","INVALID_RANGE",
                                                    "INVALID_ASSET_OR_TIME","SOURCE_CHANGED"} else "INVALID_FILE"
                        errors.append(dict(farm_id=farm,dataset_id=uid,reason=reason))
            self.history,self.archives,self.data_by_id=history,archives,data
            self.farms,self.errors,self.signature=farms,errors,sig
            self._stamps=stamps
            return self

    def summary(self):
        items=list(self.data_by_id.values())
        active=sum(len([k for k in record["cards"].values() if k])>0 for record in self.archives.values())
        return dict(scanned=sum(x["scanned"] for x in self.farms), readable=len(items),archive_events=active,
                    archive_counts={k:sum(bool(a["cards"][k]) for a in self.archives.values()) for k in TOOLS},
                    aligned=sum(i["aligned"] for i in items),power=sum(i["power_ready"] for i in items),
                    forecast_data=sum(i["forecast_data"] for i in items),
                    forecast_enabled=any(i['capabilities']['forecast_enabled'] for i in items),
                    rows=sum(i["rows"] for i in items),assets=len({(i["farm_id"],i["asset_id"]) for i in items}))

    def list_scada_datasets(self):
        summary=self.summary()
        reason=[] if summary["readable"] else [MISSING]
        if not summary["archive_events"]:
            reason.append("MISSING_ARCHIVE")
        fields=("farm_id","dataset_id","event_id","asset_id","start","last","end","default_start","default_end",
                "step_seconds","power_ready","aligned","alignment","alignment_code","archive_key",
                "reason_codes","data_version","rows","forecast_data","status_verified","event_start","event_end",
                "availability","capabilities")
        return dict(scan=SCAN,summary=summary,reason_codes=reason,farms=self.farms,errors=self.errors,
                    availability="unavailable" if not items_available(summary) else "partial" if reason or
                    summary["power"]<summary["scanned"] else "available",
                    datasets=[{k:d[k] for k in fields} for d in self.data_by_id.values()],
                    archives=[dict(event_id=k,farm_id="C",channels=[n for n,v in a["cards"].items() if v],
                                   version=a["version"]) for k,a in self.archives.items()])

    def get_data_quality(self, dataset_id):
        return self.data_by_id[dataset_id]


def items_available(summary):
    return summary["readable"] or summary["archive_events"]


def audit(catalog,folder):
    catalog.scan()
    report=catalog.list_scada_datasets()
    report.update(files=list(catalog.data_by_id.values()),algorithm=VERSION,
                  archive_inventory=[dict(event_id=k,version=rec["version"],
                    channels={name:None if card is None else {field:card.get(field) for field in
                              ("source","start","end","samples","asset_id")} for name,card in rec["cards"].items()})
                                     for k,rec in catalog.archives.items()])
    summary=report["summary"]
    n=summary["scanned"]
    lines=["# 本地 SCADA 盘点 · 历史复盘","",f"本机发现 {n} 个 CSV，按实际文件计数。","",
           "| 指标 | 文件数 / 分母 | 排除口径 |","|---|---:|---|",
           f"| 已扫描 | {n}/{n} | 本机三场 datasets 目录中的 CSV |",
           f"| 可读时序 | {summary['readable']}/{n} | 无效文件详见 errors |",
           f"| 可对齐三路归档 | {summary['aligned']}/{n} | 核对字节数、CRC32、机组、行数和各时间边界 |",
           f"| 可做功率分析 | {summary['power']}/{n} | 默认评估段有可比样本及有效分母 |",
           f"| 具备预测输入条件 | {summary['forecast_data']}/{n} | 有训练段及可形成连续 144 格输入和 6 格后续的评估目标 |",
           "",f"三路独立归档可读事件 {summary['archive_events']} 项。M1 未开放预测，已执行预测 0 项。",
           "匿名功率保留原数据尺度。末条之后的缺口终点未知，不补齐。","",
           "| 场站 | 可读文件 | 机组 | 行数 | 对齐 | 功率 | 预测输入 | 排除原因 |","|---|---:|---:|---:|---:|---:|---:|---|"]
    for farm in catalog.farms:
        items=[r for r in report["files"] if r["farm_id"]==farm["farm_id"]]
        reasons=Counter(c for r in items for c in r["reason_codes"]+([r["alignment_code"]] if not r["aligned"] else []))
        lines.append("| "+" | ".join(map(str,[farm["farm_id"],f"{len(items)}/{farm['scanned']}",len(set(r["asset_id"] for r in items)),
                    sum(r["rows"] for r in items),*(sum(r[k] for r in items) for k in ("aligned","power_ready","forecast_data")),
                    dict(reasons) or farm["missing"] or "无"]))+" |")
    lines+=["","逐文件清单见 catalog.json。仅统计数据条件，未训练、预测或跨文件合并时间轴。"]
    folder.mkdir(parents=True,exist_ok=False)
    (folder/"catalog.json").write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    (folder/"AUDIT.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return summary


if __name__=="__main__":
    out=PROJECT/"reports/scada"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    print(audit(Catalog(),out),out)
