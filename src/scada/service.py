"""服务端只读工具。每次调用带来源、耗时及有效数量，缓存只保留已算好的文件内证据。"""
from collections import OrderedDict
import csv
from datetime import datetime
from io import StringIO
import json
from threading import RLock
from time import perf_counter
from uuid import uuid4

from .analysis import summarize_operating_states, build_power_curve, analyze_power_gap
from .catalog import Catalog, MISSING, SCAN
from .history import TOOLS
from .readers import read_projection, digest, timestamp
from .schema import VERSION
from ..agent.governance import Controller, Fault, classify, fingerprint
from ..agent.isolation import local_capacity

_log_lock=RLock()

ACTIONS={"compare_operating_profiles":"统计共同风速箱与稳定性","evaluate_virtual_sensor":"冻结温度估计并独立评分",
         "search_similar_windows":"检索相似历史曲线","get_window_followup":"读取冻结片段后续一小时",
         "forecast_power":"冻结短时功率预测","reveal_forecast_actuals":"核对目标采样格",
         "evaluate_forecasts":"复核同起点评分","inspect_window":"核查采样窗口","read_projection":"读取本地测量投影",
         "list_scada_datasets":"清点本地文件","get_data_quality":"核对时间格",
         "read_scada_evidence":"复核选区证据",
         "summarize_operating_states":"统计状态","build_power_curve":"建立参照曲线",
         "analyze_power_gap":"计算出力差距","get_offline_prediction":"读取离线判断",
         "get_streaming_episodes":"读取流式告警","get_early_warning":"读取提前预警"}


class Problem(Exception):
    def __init__(self, code, message, status=422):
        self.code, self.message, self.status=code, message, status


class Trace:
    """本轮的工具记录和只读预算。不记录问题、行值、请求头、原始参数。"""
    def __init__(self,sid="",task_id=None,*,limits=None,run_id=None,started=None,cancel=None):
        self.at=started if started is not None else perf_counter()
        self.run_id=run_id or uuid4().hex
        self.task_id=task_id or uuid4().hex
        self.sid=digest(sid)[:16] if sid else None
        self.user=None
        self.actions=[]
        self.check_ms=self.wait_ms=0.
        self.control=Controller(limits,start=self.at,cancel=cancel,slots=local_capacity())
        self.scope={}
        self.publish=None
        self.empty_checks=set()

    def _send(self,row):
        if self.publish:self.publish(self.public(row))

    def public(self,row):
        return {k:v for k,v in row.items() if k not in ("started","deadline","worker_pid")}

    def call(self,fn,source,size,*args,cached=False,sufficient=None,params=None,proofs=None,
             supplement=False,isolated=False,validate=None):
        name="analyze_power_gap" if fn is _power_grid else fn.__name__
        if name not in ACTIONS:raise Fault("unknown_tool")
        ctrl=self.control
        key=fingerprint(name,params or {"source":source},
                        dict(user=self.user,session=self.sid,task=self.task_id,scope=self.scope,algorithm=VERSION))
        try:
            row=ctrl.begin(name,key,supplement)
        except Fault as exc:
            blocked=ctrl.blocked(name,key,exc.code)
            blocked.update(action=ACTIONS[name],source=source,samples=0,task_id=self.task_id,run_id=self.run_id,
                           trace_id=self.run_id,session_ref=self.sid,user_ref=self.user,queue_ms=self.wait_ms)
            self.actions.append(blocked)
            self._send(blocked)
            raise
        row.update(action=ACTIONS[name],source=source,samples=0,task_id=self.task_id,run_id=self.run_id,
                   trace_id=self.run_id,session_ref=self.sid,user_ref=self.user,queue_ms=self.wait_ms,
                   remaining=ctrl.remaining())
        if name=="inspect_window" and params:
            row["window"]={k:params[k] for k in ("start","end","signal") if k in params}
        error=None
        valid=False
        additions=[]
        try:
            self._send(row)
            ctrl.check(row["deadline"])
            row["status"]="running"
            self._send(row)
            if key in self.empty_checks:
                row["skipped"]=True
                raise Fault("repeat")
            if key in ctrl.cache:
                row["cache_hit"]=True
                result=ctrl.cache[key]
            else:
                row["cache_hit"]=cached
                result=ctrl.attempt(row,fn,*args,isolated=isolated)
            if validate and not validate(result):raise Fault("invalid_output")
            ctrl.check(row["deadline"])
            row["samples"]=size(result)
            if type(row["samples"]) is not int or row["samples"]<0:raise Fault("invalid_output")
            valid=bool(sufficient(result)) if sufficient else True
            if valid:
                additions=proofs(result) if proofs else [key]
                ctrl.check(row["deadline"])
                if params is not None and additions:ctrl.cache[key]=result
            else:
                if supplement:self.empty_checks.add(key)
                row["limitation"]="unsupported_state" if name=="summarize_operating_states" else "missing_data"
            return result
        except Exception as exc:
            error=classify(exc)
            raise
        finally:
            ctrl.finish(row,additions,error,not valid)
            if row.get("skipped"):
                row.update(status="skipped",stop_reason="repeat")
                ctrl.stop="repeat"
            row["total_ms"]=round((perf_counter()-self.at)*1000,3)
            item=self.public(row)
            self.actions.append(item)
            self._send(item)

    def finish(self, folder, added=0, origin="python", failure=None):
        ctrl=self.control
        meta=dict(trace_id=self.run_id,run_id=self.run_id,task_id=self.task_id,actions=self.actions,
                  session_ref=self.sid,user_ref=self.user,queue_ms=round(self.wait_ms,3),validation_ms=round(self.check_ms,3),
                  total_ms=round(1000*(perf_counter()-self.at),3),
                  tool_ms=round(sum(x["latency_ms"] for x in self.actions),3),
                  retries=ctrl.retries,retrieval_ms=0,model_ms=0,usage_complete=True,total_tokens=0,
                  token_source="no_model",remaining=ctrl.remaining(),stop_reason=ctrl.stop,
                  new_evidence=added or len(ctrl.proofs),generation=origin,first_failure=ctrl.first_failure or failure)
        if folder:
            folder.mkdir(parents=True,exist_ok=True)
            with _log_lock, (folder/(datetime.now().strftime("%Y%m%d")+".jsonl")).open("a",encoding="utf-8") as f:
                f.write(json.dumps(meta,ensure_ascii=False)+"\n")
        return meta


def _power_grid(dataset,grid,states,curve,rules):
    # 原算法会就地更新 grid。进程边界返回同一份已标记的网格，保证 CSV 与页面一致。
    result=analyze_power_gap(dataset,grid,states,curve,rules)
    return result,grid


def preview(grid):
    # 仅抽样绘图，保留每段边界和局部极值。断采、无效值以及状态改变都不会被跨越。
    step=max(1,len(grid)//1800)
    indices={0,len(grid)-1}
    for i in range(0,len(grid),step):
        group=[j for j in range(i,min(len(grid),i+step)) if grid[j]["power"] is not None]
        if group:
            indices.add(min(group,key=lambda j:grid[j]["power"]))
            indices.add(max(group,key=lambda j:grid[j]["power"]))
    for i in range(1,len(grid)):
        a,b=grid[i-1],grid[i]
        if a["state"]!=b["state"] or (a["power"] is None)!=(b["power"] is None) or a["below"]!=b["below"]:
            indices.update((i-1,i))
    return [dict(index=i,**{k:grid[i][k] for k in
            ("time","wind","power","state","reference","p10","below","reason")}) for i in sorted(indices)]


def project_evidence(result):
    scope=result["scope"]
    task=result["task_id"]
    records={}
    def add(kind,source,rule,denom,signals,unit,**extra):
        eid=f"{kind}-{task[:12]}"
        records[kind]=dict(evidence_id=eid,scope=scope,source=source,rule=rule,denominator=denom,
                           signals=signals,unit=unit,version=VERSION,**extra)
        return eid
    if result["kind"]=="raw":
        d=result["quality"]
        cols=[d["schema"]["wind"],d["schema"]["power"],"status_type_id"]
        c=result["counts"]
        add("S",scope["dataset_id"],"左闭右开，按预期时间格计数",c["expected"],["status_type_id"],"格")
        ref=result["reference"]
        for kind,rule,denom in [("B","历史状态 0，同箱分位数",ref["samples"]),
                                ("P","同一组可比点先求和再作比",result["values"]["reference_sum"])]:
            add(kind,scope["dataset_id"],rule,denom,cols,result["unit"],
                reference={k:ref[k] for k in ("start","end","source")},parameters=result["parameters"])
        for w in result["values"]["windows"]:
            w["evidence_id"]=add("L"+str(w["index"]+1),scope["dataset_id"],"连续实测严格低于同箱 P10",
                w["samples"],cols,result["unit"],start=w["start"],end=w["end"],
                reference_id=records["B"]["evidence_id"],parameters=result["parameters"])
    else:
        if result["sampling"]:
            sampling=result["sampling"]
            add("D0",scope["dataset_id"],"事件窗口内实际缺失时间格",sampling["expected"],
                ["time_stamp"],"格",raw_version=sampling["version"])
        for name,tag in zip(TOOLS,("D1","D2","D3")):
            card=result["cards"][name]
            if card:
                add(tag,card["source"],"独立历史输出",card["samples"],[name],
                    ("概率" if tag=="D1" else "段" if tag=="D2" else "天"),start=card["start"],end=card["end"])
    result.update(evidence=records,evidence_ids=[r["evidence_id"] for r in records.values()])


class Workspace:
    def __init__(self,catalog=None,log_dir=None):
        self.catalog=catalog or Catalog()
        self.log_dir=log_dir
        self.lock=RLock()
        self.results=OrderedDict()
        self.agent=None

    def list_scada_datasets(self):
        return self.catalog.scan().list_scada_datasets()

    def get_data_quality(self, uid):
        cat=self.catalog.scan()
        if uid not in cat.data_by_id:
            raise Problem(MISSING,"未找到可读文件，请检查本机数据目录。",404)
        return cat.get_data_quality(uid)

    def remember(self,sid,trace,result,grid):
        result.update(task_id=trace.task_id)
        project_evidence(result)
        result["trace"]=trace.finish(self.log_dir,len(result["evidence"]))
        # 只保留有限个最近任务，严禁根据客户端传来的分析结果或引用内容生成答复。
        with self.lock:
            self.results[trace.task_id]=(digest(sid),result,grid)
            while len(self.results)>24 or (len(self.results)>1 and sum(len(x[2]) for x in self.results.values())>230000):
                self.results.popitem(last=False)
        return result

    def analysis(self,req,trace):
        uid=req.dataset_id
        trace.scope=dict(dataset_id=uid,data_version=req.data_version,farm_id=req.farm_id,asset_id=req.asset_id,
                         start=req.start,end=req.end,as_of=None,reference_start=req.reference_start,
                         reference_end=req.reference_end,rules=vars(req.rules()))
        d=trace.call(self.get_data_quality,uid,lambda x:x["observed"],uid)
        if (req.farm_id,req.asset_id,req.event_id,req.data_version)!=(
                d["farm_id"],d["asset_id"],d["event_id"],d["data_version"]):
            raise Problem("SCOPE_MISMATCH","文件、机组、事件或数据版本不一致，请刷新。",409)
        start,end=timestamp(req.start).isoformat(),timestamp(req.end).isoformat()
        scope=dict(farm_id=d["farm_id"],asset_id=d["asset_id"],dataset_id=uid,event_id=d["event_id"],
                   data_version=d["data_version"],start=start,end=end,mode="history",as_of=None)
        rows=trace.call(read_projection,uid,len,d,self.catalog.cache,isolated=True)
        rules=req.rules()
        grid,states=trace.call(summarize_operating_states,uid,lambda x:len(x[0]),d,rows,start,end,
                               sufficient=lambda _:d["status_verified"],isolated=True)
        left,right=(timestamp(v).isoformat() if v else None for v in (req.reference_start,req.reference_end))
        curve=trace.call(build_power_curve,uid,lambda x:x["samples"],d,rows,start,rules,left,right,
                         sufficient=lambda x:bool(x["valid_bins"]),isolated=True)
        result,grid=trace.call(_power_grid,uid,lambda x:x[0]["counts"]["comparable"],d,grid,states,curve,rules,
                          sufficient=lambda x:x[0]["values"]["relative_gap"] is not None,isolated=True)
        trace.control.check()
        if (self.catalog.current_dataset(uid) or {}).get("data_version")!=req.data_version:
            raise Problem("SOURCE_CHANGED","数据发生变化，请重新分析。",409)
        result.update(kind="raw",scope=scope,quality=d,points=preview(grid))
        return self.remember(req.session_id,trace,result,grid)

    def history(self,req,trace):
        cat=self.catalog.scan()
        record=cat.archives.get(req.event_id)
        if not record or req.farm_id!="C":
            raise Problem("MISSING_ARCHIVE","此风场和事件没有单路归档。",404)
        bound=cat.data_by_id.get("C-"+req.event_id) or {}
        trace.scope=dict(event_id=req.event_id,farm_id=req.farm_id,data_version=record["version"],as_of=None,
                         dataset_id=bound.get("dataset_id"),asset_id=bound.get("asset_id"),
                         start=bound.get("event_start"),end=bound.get("event_end"))
        cards={}
        for name in TOOLS:
            # 构建目录时独立校验过的来源才可再次调用；缺少一路不阻断其它两路。
            cards[name]=None
            if record["cards"][name]:
                cards[name]=trace.call(getattr(cat.history,name),f"C · 事件 {req.event_id}",
                                       lambda c:c["samples"],req.event_id)
        d=cat.data_by_id.get("C-"+req.event_id)
        aligned=bool(d and d["aligned"])
        if digest(cards)!=record["version"]:
            raise Problem("SOURCE_CHANGED","归档已变更，请刷新。",409)
        assets={c["asset_id"] for c in cards.values() if c and c.get("asset_id")}
        scope=dict(mode="history",farm_id="C",dataset_id=d["dataset_id"] if aligned else None,
                   event_id=req.event_id,asset_id=next(iter(assets)) if len(assets)==1 else None,
                   data_version=record["version"],start=d["event_start"] if aligned else None,
                   end=d["event_end"] if aligned else None,as_of=None)
        sampling=None
        if aligned:
            source=trace.call(self.get_data_quality,d["dataset_id"],lambda v:v["observed"],d["dataset_id"],cached=True)
            # 仅截取已核实事件范围内的缺口，不把训练期或别的文件中的间断带入回答。
            start,end=scope["start"],scope["end"]
            step=source["step_seconds"]
            gaps=[]
            for g in source["gaps"]:
                a,b=max(start,g["start"]),min(end,g["end"])
                if a<b:
                    gaps.append(dict(start=a,end=b,missing=int((timestamp(b)-timestamp(a)).total_seconds()/step)))
            missing_points=sum(g["missing"] for g in gaps)
            sampling=dict(version=source["data_version"],gaps=gaps,missing=missing_points,
                          hours=missing_points*step/3600,step_seconds=step,
                          expected=int((timestamp(end)-timestamp(start)).total_seconds()/step))
        missing=[n for n in TOOLS if cards[n] is None]
        codes=(["TIME_UNVERIFIED"] if not aligned else [])+(["MISSING_ARCHIVE"] if missing else [])
        result=dict(kind="history",scope=scope,cards=cards,sampling=sampling,aligned=aligned,overlay_allowed=aligned,
                    reason_codes=codes,availability="unavailable" if len(missing)==3 else "partial" if codes else "available",
                    limitations=["历史检测记录不能直接确认故障或设备健康。"]+
                                ([] if aligned else ["时间轴未核实，仅分列展示，不与原始曲线叠加或计算。"]))
        return self.remember(req.session_id,trace,result,[])

    def selection(self,req):
        with self.lock:
            task=self.results.get(req.task_id)
            if not task or task[0]!=digest(req.session_id):
                raise Problem("TASK_NOT_FOUND","本次证据不可用，请重新分析。",404)
            _,result,grid=task
            return result,grid

    def resolve(self,req):
        result,grid=self.selection(req)
        s=result["scope"]
        cat=self.catalog.scan()
        current=(cat.data_by_id.get(s["dataset_id"],{}).get("data_version") if result["kind"]=="raw"
                 else cat.archives.get(s["event_id"],{}).get("version"))
        if result.get("sampling") and result["sampling"]["version"]!=cat.data_by_id.get(s["dataset_id"],{}).get("data_version"):
            raise Problem("SOURCE_CHANGED","原始时间轴已更新，请重新载入归档。",409)
        if current!=s["data_version"] or (result["kind"]=="history" and result["aligned"]!=bool(
                cat.data_by_id.get("C-"+s["event_id"],{}).get("aligned"))):
            raise Problem("SOURCE_CHANGED","证据版本已过期，请重新分析。",409)
        return result,grid


def export(result,grid,fmt):
    if fmt=="json":
        return json.dumps({k:v for k,v in result.items() if k not in ("points","trace")},
                          ensure_ascii=False,allow_nan=False,indent=2)
    if not grid:
        raise Problem("MISSING_RAW","当前为独立历史归档，没有原始时序明细。")
    # 保护电子表格读者，未经解析的异常文本不能被当作公式。
    def cell(x):
        if isinstance(x,str) and x.lstrip().startswith(("=","+","-","@")):
            try:
                float(x)
            except ValueError:
                return "'"+x
        return x
    s=StringIO()
    fields=list(grid[0])
    writer=csv.writer(s)
    writer.writerow(["dataset_id","asset_id","event_id","evidence_id","window_id",*fields])
    scope=result["scope"]
    window_ids={j:w["evidence_id"] for w in result["values"]["windows"] for j in range(w["first"],w["stop"])}
    for i,r in enumerate(grid):
        writer.writerow([scope["dataset_id"],scope["asset_id"],scope["event_id"],
                         result["evidence"]["P"]["evidence_id"],window_ids.get(i),*(cell(r[k]) for k in fields)])
    return s.getvalue()
