"""分块读取宽表，生成只有时间、索引、划分、状态、两列测量的只读投影。"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zlib import crc32

from ..paths import PROJECT

CACHE = PROJECT / ".scada_cache" / "projection-v1"
# 列名来自各场字典；本层只读取候选列。是否能解释、能否建曲线另由 schema 核实。
FIELDS = {"A": ("wind_speed_3_avg", "power_30_avg"),
          "B": ("wind_speed_61_avg", "power_62_avg"),
          "C": ("wind_speed_236_avg", "power_6_avg")}


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def identity(path: Path):
    try:
        s = path.stat()
        return (str(path.resolve()), s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    except FileNotFoundError:
        return None


def dialect(data):
    try:
        line = data.decode("utf-8-sig")
        encoding = "utf-8-sig"
    except UnicodeDecodeError:
        line, encoding = data.decode("latin1"), "latin1"
    head = line.splitlines()[0]
    return encoding, ";" if head.count(";") > head.count(",") else ","


def table(path):
    """只处理小型字典和事件表，按字节判断格式，不把事后标签传给分析。"""
    if not path.is_file():
        return [], None
    raw = path.read_bytes()
    try:
        enc, sep = dialect(raw)
        records = list(csv.DictReader(raw.decode(enc).splitlines(), delimiter=sep, strict=True))
    except (IndexError, ValueError, csv.Error):
        return [], None
    return records, dict(encoding=enc, delimiter=sep, version=hashlib.sha256(raw).hexdigest(), rows=len(records))


def timestamp(s):
    t = datetime.fromisoformat(s)
    if t.tzinfo or t.microsecond:
        raise ValueError("INVALID_LOCAL_TIME")
    return t


def _collect(path, farm):
    # 在内存中最多保留一个文件的投影。整行哈希用于发现未选中列的同时间差异。
    seen, conflicts, assets, stats = {}, set(), set(), Counter()
    sha, crc = hashlib.sha256(), 0
    with path.open("rb", buffering=4*1024*1024) as f:
        head = f.readline()
        sha.update(head)
        crc = crc32(head, crc)
        enc, delim = dialect(head)
        fields = next(csv.reader([head.decode(enc).strip()], delimiter=delim))
        if len(fields) != len(set(fields)) or not {"time_stamp", "asset_id"} <= set(fields):
            raise ValueError("INVALID_HEADER")
        needed = ["time_stamp","asset_id","status_type_id",*FIELDS[farm],"train_test","id"]
        ix = [fields.index(key) if key in fields else None for key in needed]
        width, sep = len(fields), delim.encode()
        # C 场两个关键测量在 957 列的两端，避免为每行分配几百个临时字符串。
        left = max((i for i in ix if i is not None and i < width//2), default=-1)+1
        right = width-min((i for i in ix if i is not None and i >= width//2), default=width)
        for n, raw in enumerate(f, 2):
            sha.update(raw)
            crc = crc32(raw, crc)
            line = raw.rstrip(b"\r\n")
            if not line:
                continue
            stats["rows"] += 1
            if b'"' in line:
                values = next(csv.reader([line.decode(enc)], delimiter=delim, strict=True))
                if len(values) != width:
                    stats["bad_width"] += 1
                    continue
                row = [values[i] if i is not None else "" for i in ix]
            else:
                if line.count(sep) != width-1:
                    stats["bad_width"] += 1
                    continue
                first, last = line.split(sep, left), line.rsplit(sep, right)
                row = [("" if i is None else (first[i] if i < left else last[i-width]).decode(enc))
                       for i in ix]
            try:
                t = timestamp(row[0]).isoformat()
            except ValueError:
                stats["invalid_time"] += 1
                continue
            assets.add(row[1])
            h = hashlib.sha256(line).digest()
            if t in seen:
                if seen[t][0] == h:
                    stats["duplicates"] += 1
                else:
                    conflicts.add(t)
                continue
            seen[t] = (h, [t, *row[2:], n])
    if not seen or len(assets) != 1 or not next(iter(assets)).isascii() or not next(iter(assets)).isdigit():
        raise ValueError("INVALID_ASSET_OR_TIME")
    ordered = sorted(seen)
    rows = [seen[k][1] for k in ordered if k not in conflicts]
    info = dict(asset_id=next(iter(assets)), start=ordered[0], last=ordered[-1],
                raw_version=sha.hexdigest(), bytes=path.stat().st_size, crc32=f"{crc:08x}",
                fields=len(fields), signals=[k for k in needed if k in fields],
                missing_columns=[k for k in needed if k not in fields], delimiter=delim, encoding=enc,
                rows=stats["rows"], duplicates=stats["duplicates"], conflicts=sorted(conflicts),
                bad_width=stats["bad_width"], invalid_time=stats["invalid_time"], observed=len(rows))
    return info, rows


def project_file(path, farm, cache=CACHE, refresh=False):
    """缓存只用于同一输入快照。索引含文件身份，投影还绑定完整字节摘要。"""
    before = identity(path)
    stamp = digest([before, farm, FIELDS[farm]])
    index = cache / (stamp+".json")
    if not refresh and index.is_file():
        info = json.loads(index.read_text(encoding="utf-8"))
        if (cache / (info["raw_version"]+".gz")).is_file():
            return info
    info, rows = _collect(path, farm)
    if before != identity(path):
        raise ValueError("SOURCE_CHANGED")
    cache.mkdir(parents=True, exist_ok=True)
    tmp = cache / uuid4().hex
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=1) as out:
        json.dump(rows, out, separators=(",", ":"))
    os.replace(tmp, cache / (info["raw_version"]+".gz"))
    tmp.write_text(json.dumps(info), encoding="utf-8")
    os.replace(tmp, index)
    return info


def read_projection(info, cache=CACHE):
    with gzip.open(cache / (info["raw_version"]+".gz"), "rt", encoding="utf-8") as stream:
        return json.load(stream)
