"""M5 专用只读投影。核对字段说明、原始指纹和采样格，绝不向 M0-M4 回写。"""
import csv
from hashlib import sha256
import os
from pathlib import Path
from uuid import uuid4

import numpy as np

from ..paths import CARE_ROOT
from .forecast import plan_for, position
from .readers import table, digest, CACHE, timestamp
from .quality import value

# 严格按各场随附字典核对。不同场的温度/振动定义不同，不混合量纲。
SENSORS = {
    "A": {"target": (43,"Nacelle temperature","�C"), "ambient": (0,"Ambient temperature","�C"),
          "rotor": (52,"Rotor rpm","rpm")},
    "B": {"target": (22,"Hub temperature","�C"), "ambient": (8,"Outside temperature","�C"),
          "rotor": (25,"Rotor speed","rpm"), "vibration": (54,"Drive train vibration axis Z","mG")},
    "C": {"target": (18,"Generator cooling air temperature A","Celsius"), "ambient": (7,"Ambient temperature","Celsius"),
          "rotor": (144,"Rotor speed 1","1/min"), "vibration": (90,"Nacelle vibration longitudinal 1","m/s^2")},
}
TARGETS = dict(A="机舱温度", B="轮毂温度", C="发电机冷却空气温度 A")
COLUMNS = ("power","wind","status","target","ambient","rotor","vibration")
PROJECTION = digest(Path(__file__).read_text("utf8"))


def raw_path(d, root=CARE_ROOT):
    return root / ("Wind Farm "+d["farm_id"]) / "datasets" / (d["dataset_id"].split("-")[1]+".csv")


def mapping(d, root=CARE_ROOT):
    schema = d["schema"]
    path = raw_path(d,root)
    rows, meta = table(path.parent.parent/"feature_description.csv")
    if not meta or meta["version"] != schema["dictionary"]["version"]:
        raise ValueError("SOURCE_CHANGED")
    with path.open("r",encoding=d["encoding"]) as f:
        names = next(csv.reader(f,delimiter=d["delimiter"]))
    fields = {}
    for role in COLUMNS:
        if role == "status":
            name = "status_type_id"
            fields[role] = dict(field=name, description="运行状态码", unit="code",
                                verified=schema["status_verified"], present=name in names)
            continue
        std = role == "vibration"
        if role in ("power","wind"):
            name = schema[role]
            checked = schema[role+"_verified"]
        else:
            if role not in SENSORS[d["farm_id"]]:
                continue
            i,desc,unit = SENSORS[d["farm_id"]][role]
            name = f"sensor_{i}_" + ("std" if std else "avg")
            checked = True
        match = [r for r in rows if r["sensor_name"]==name.rsplit("_",1)[0]]
        row = match[0] if len(match)==1 else {}
        if role not in ("wind","power"):
            checked = (row.get("description"),row.get("unit"))==(desc,unit)
        checked = checked and ("std_dev" if std else "average") in row.get("statistics_type","").split(",")
        fields[role] = dict(field=name, description=row.get("description"), unit=row.get("unit"),
                            verified=checked, present=name in names)
    return fields


def project(d, cache=CACHE, root=CARE_ROOT):
    """每次只展开一个文件的七列。真实空行、冲突与非有限读数均留空。"""
    plan = plan_for(d)
    if plan["reason"]:
        raise ValueError(plan["reason"])
    fields = mapping(d,root)
    path = raw_path(d,root)
    dest = cache/"m5"/(digest([d["data_version"],fields,PROJECTION])+".npy")
    if not dest.exists():
        dest.parent.mkdir(parents=True,exist_ok=True)
        a = np.full((plan["length"],len(COLUMNS)),np.nan)
        sha = sha256()
        with path.open("rb",buffering=4*1024*1024) as stream:
            head = stream.readline()
            sha.update(head)
            names = next(csv.reader([head.decode(d["encoding"])],delimiter=d["delimiter"]))
            indices = [(COLUMNS.index(k),names.index(v["field"])) for k,v in fields.items()
                       if v["present"] and (v["verified"] or k=="status")]
            t = names.index("time_stamp")
            sep = d["delimiter"].encode()
            for line in stream:
                sha.update(line)
                if not line.strip():
                    continue
                row = (next(csv.reader([line.decode(d["encoding"])],delimiter=d["delimiter"]))
                       if b'"' in line else line.split(sep))
                stamp = row[t] if isinstance(row[t],str) else row[t].decode()
                j = position(plan,stamp)
                for col,ix in indices:
                    a[j,col] = value(row[ix],wind=col==1)
        if sha.hexdigest()!=d["raw_version"]:
            raise ValueError("SOURCE_CHANGED")
        for ts in d["conflicts"]:
            a[position(plan,ts)] = np.nan
        tmp = dest.with_name(uuid4().hex+".tmp")
        with tmp.open("xb") as out:
            np.save(out,a,allow_pickle=False)
        os.replace(tmp,dest)
    a = np.load(dest,mmap_mode="r",allow_pickle=False)
    if a.shape != (plan["length"],len(COLUMNS)):
        raise ValueError("SOURCE_CHANGED")
    return dict(zip(COLUMNS,a.T))
