"""直接读三路实验输出。历史事件聚合工具依赖融合宽表，故不用于新工作台。"""
import json
from datetime import timedelta

from ..evidence.repository import Repository, OFFLINE, CAE, FILES, read_csv
from ..evidence.validators import EvidenceError, interval, number, count, status, stamp, flag, require, field
from .readers import digest, timestamp

ERRORS = (EvidenceError, OSError, ValueError, KeyError, TypeError, IndexError)
TOOLS = ("get_offline_prediction", "get_streaming_episodes", "get_early_warning")


def _indexed(path):
    items = {}
    try:
        for row in read_csv(path,"index"):
            key = field(row,"event_id")
            require(key not in items, "event_id")
            items[key] = row
    except ERRORS:
        return {}
    return items


def _span(a,b):
    return dict(start=a.isoformat(), end=b.isoformat())


class History:
    def __init__(self, root):
        self.repo = Repository(root)
        self.channels = {}
        for name in ("offline","evaluation","convae"):
            try:
                self.channels[name] = self.repo.index(name)
            except ERRORS:
                self.channels[name] = {}
        self.keys = sorted(set().union(*self.channels.values()), key=int)
        self.windows = _indexed(root/OFFLINE/"ml_event_feature_matrix.csv")
        self.audit = _indexed(root/"reports/CARE_v1_Wind_Farm_C/row_checks.csv")
        try:
            self.buffer = self.repo.config["event_buffer_hours"]  # 仅既有窗口参数，无综合结论
        except ERRORS:
            self.buffer = None
        try:
            config = json.loads((root/CAE/"run_config.json").read_text(encoding="utf-8-sig"))
            self.lookback = number(config["test_lookback_days"], "days")
        except ERRORS:
            self.lookback = None

    def get_offline_prediction(self, key):
        row = self.channels["offline"][key]
        a = stamp(row,"metadata_start")
        end = None
        if key in self.windows:
            begin,end = interval(self.windows[key],"metadata_start","metadata_end")
            require(a == begin, "offline_time")
        return dict(source="离线 V2 · 事件预测与特征矩阵", start=a.isoformat(),
                    end=end.isoformat() if end else None, status=status(row,"final_status"),
                    probability=number(field(row,"mean_anomaly_probability"),"probability",1),
                    samples=count(row,"cv_prediction_count"))

    def get_streaming_episodes(self, key):
        row = self.channels["evaluation"][key]
        require(row["farm_id"]=="C" and flag(row,"source_result_available"), "streaming")
        a,b = interval(row,"metadata_start","metadata_end")
        episodes = self.repo.episodes.get(key,[])
        require(len(episodes)==count(row,"event_episode_count"),"count")
        related, assets = [], set()
        for ep in episodes:
            require(ep["farm_id"]=="C" and ep["asset_id"].isdigit(), "asset")
            assets.add(ep["asset_id"])
            x,y = interval(ep,"start_time","end_time")
            if self.buffer is not None:
                extra = timedelta(hours=self.buffer)
                if y>=a-extra and x<=b+extra:
                    related.append(_span(x,y))
        require(len(assets)<=1,"asset")
        return dict(source="流式 V5 · 事件评估与告警段", **_span(a,b), samples=len(episodes),
                    asset_id=next(iter(assets),None), rows=count(row,"row_count_total"),
                    meaningful=flag(row,"meaningful_detected"), buffer_hours=self.buffer,
                    count=len(related) if self.buffer is not None else None, episodes=related)

    def get_early_warning(self, key):
        row = self.channels["convae"][key]
        require(self.lookback is not None and row["asset_id"].isdigit(),"config")
        a,b = interval(row,"interval_start","interval_end")
        x,y = interval(row,"data_start","data_end")
        paths = list((self.repo.root/CAE).glob(f"event_{key}_*/warning_episodes.csv"))
        require(len(paths)==1,"warnings")
        source = read_csv(paths[0],"warnings")
        require(len(source)==count(row,"total_warning_episode_count"), "count")
        lower = a-timedelta(days=self.lookback)
        warnings = []
        for item in source:
            start,end = interval(item,"episode_start","episode_end")
            if end>=lower and start<a:
                # n_windows 描述原告警段。跨界时不冒充回看区间内的计数。
                warnings.append(dict(**_span(start,end), windows=count(item,"n_windows"),
                                     span_hours=(end-start).total_seconds()/3600))
        warnings.sort(key=lambda r:r["start"])
        require(bool(warnings)==flag(row,"pre_interval_warning_detected"),"warning_status")
        lead = None
        if warnings:
            first = timestamp(warnings[0]["start"])
            lead = (a-first).total_seconds()/86400
            require(first==stamp(row,"first_pre_interval_warning") and
                    abs(lead-number(row["lead_time_days"],"lead"))<1e-4,"lead_time")
        return dict(source="ConvAE · 事件结果与预警片段", **_span(a,b), asset_id=row["asset_id"],
                    data_start=x.isoformat(),data_end=y.isoformat(),lookback_start=lower.isoformat(),
                    lookback_days=self.lookback, samples=count(row,"test_windows"),
                    detected=bool(warnings),lead_days=lead,episodes=warnings)

    def record(self, key):
        cards = {}
        for name in TOOLS:
            try:
                cards[name]=getattr(self,name)(key)
            except ERRORS:
                cards[name]=None
        return dict(farm_id="C",event_id=key,cards=cards,version=digest(cards))

    def aligned(self, data, record):
        # 只在文件版本、机组、数据边界、事件边界和实测行数全部相符时承认对齐。
        if not record or data["farm_id"]!="C":
            return False
        try:
            audit=self.audit[data["event_id"]]
            off,stream,ae=(record["cards"][k] for k in TOOLS)
            a,b=data["event_start"],data["event_end"]
            return (bool(a and b) and all(c["start"]==a and c["end"]==b for c in (off,stream,ae))
                    and data["asset_id"]==ae["asset_id"]==audit["asset_id"]
                    and stream["asset_id"] in (None,data["asset_id"])
                    and data["start"]==ae["data_start"]==stamp(audit,"data_start").isoformat()
                    and data["last"]==ae["data_end"]==stamp(audit,"data_end").isoformat()
                    and data["rows"]==stream["rows"]==int(audit["rows"])
                    and data["bytes"]==int(audit["bytes"]) and data["crc32"]==audit["crc32"]
                    and flag(audit,"zip_match"))
        except ERRORS:
            return False


def archive_paths(root):
    for k in ("offline","evaluation","episodes","convae","manifest"):
        yield root/FILES[k]
    yield root/OFFLINE/"ml_event_feature_matrix.csv"
    yield root/CAE/"run_config.json"
    yield root/"reports/CARE_v1_Wind_Farm_C/row_checks.csv"
    yield from sorted((root/CAE).glob("event_*_*/warning_episodes.csv"))
