"""数值与陈述由同一份经校验的文件级证据生成。模型只能选择引用，不能写结论。"""
import csv,io,json,time
from html import escape
from pathlib import Path
from uuid import uuid4
from .readers import digest
from .profiles import aggregate
from ..retrieval.evidence_gate import check_review
from .orchestrator import NAMES

LIMIT="历史文件各自计时，功率为原数据尺度。缺测不能证明停机，三路检测均不能单独确诊。没有外部天气、电价、维修或调度证据。"
RULE="状态 0，历史风速箱宽 0.5 m/s，至少 30 格，连续 6 格低于 P10。相对差为 Σ(P50−实测)/ΣP50。相似检索以最长片段末格为截止，回看 6 小时，仅查更早历史及已结束的续段。"
def fmt(x):
    return "不可用" if x is None else f"{x:.5g}"


def describe(n,a):
    if a.get("reason"):return a["reason"]
    if n=="inspect_quality":return f"记录 {a['rows']}，缺格 {a['missing_rows']}"
    if n=="pair_temperature":return f"末小时配对 {a['pairs']} 格，功率标准差 {fmt(a['sd'])}，温差与功率相关系数 {fmt(a['correlation'])}"
    if n=="analyze_power_gap":return f"可比 {a['counts']['comparable']} 格，差距 {fmt(a['gap_pct'])}%，持续偏低 {len(a['windows'])} 段"
    if n=="get_offline_prediction":return f"{a['status']}，异常概率 {fmt(a['probability'])}"
    if n=="get_streaming_episodes":return f"关联告警 {a['count']} 段"
    if n=="get_early_warning":return f"提前 {fmt(a['lead_days'])} 天" if a["detected"] else "未检出预警，不能证明正常"
    if n=="search_knowledge_base":return "审核引用 "+"、".join(a["refs"])
    if n=="forecast_power":return "历史起点 "+a["origin"]+"，Ridge "+ "、".join(fmt(p["Ridge"]) for p in a["points"])
    if n=="search_similar_windows":return a["t"]+" 检索到 "+str(len(a["matches"]))+" 段"
    if n=="get_window_followup":
        f=a["following"][0]
        return f"首段后续 {f['start']} 起，功率 "+" → ".join(map(fmt,f["power"]))
    if n=="compare_operating_profiles":return f"有效格 {a['profile']['counts']['valid']}"
    return a["target"]+"，24 小时遮挡 MAE "+fmt(a["metrics"]["day"]["mae"])+" "+a["unit"]


def render_report(task,run,files,scopes,selector=None):
    begin=time.perf_counter()
    if not files or len(files)!=len(scopes):raise ValueError("EMPTY")
    lines,details,trace,profiles=[],{},[],[]
    insufficient=[]
    for r,s in zip(files,scopes):
        if not check_review(r,s):raise ValueError("UNBOUND")
        uid=s["dataset_id"]
        for a in r["trace"]:
            n=a["tool"]
            k=uid+"/"+n
            v=r["evidence"][n]
            if k in details:raise ValueError("DUPLICATE")
            if "profile" in v:profiles.append(v["profile"])
            if v.get("reason"):insufficient.append(k)
            details[k]=v
            lines.append(dict(ref=k,file=uid,asset=s["asset_id"],tool=n,label=NAMES[n],
                              text=describe(n,v),status=a["status"]))
            trace.append(dict(a,trace_id=task,task_id=task,run_id=a["agent_run_id"],parent_run_id=run,
                              model_version=s["version"],tokens=None))
    comparison=None
    if profiles:
        try:comparison=aggregate(profiles)
        except ValueError:comparison={"reason":"缺少可比的不同机组，拒绝排名"}
    refs=list(details)
    errors=[]
    for i in range(2):
        try:
            proposal=selector(refs.copy(),i) if selector else refs
            if type(proposal)!=list or sorted(proposal)!=sorted(refs):raise ValueError()
            break
        except Exception:
            errors.append(dict(node="report",rule="INVALID_REFERENCE",attempt=i+1))
    method="local_fallback" if len(errors)==2 else "local_verified"
    trace.append(dict(trace_id=task,task_id=task,run_id=run,parent_run_id=None,agent_id="reporting",
      tool="render_report",action=NAMES["render_report"],tool_call_id=uuid4().hex,started_at=time.time(),
      status="completed",latency_ms=(time.perf_counter()-begin)*1000,queue_ms=0,cache_hit=False,
      retries=min(len(errors),1),fingerprint=digest(refs),evidence_ids=refs,model_version=scopes[0]["version"],
      stop_reason=method,error_type=errors[0]["rule"] if errors else None,tokens=None))
    plan=scopes[0]["plan"]
    return dict(task=task,run=run,plan=plan,lines=lines,details=details,trace=trace,
        scopes=scopes,assets=len(set((s["farm_id"],s["asset_id"]) for s in scopes)),comparison=comparison,
        rule=RULE,limit=LIMIT,missing=insufficient,method=method,errors=errors,
        recommendation="建议人工核对低出力区间及独立证据" if any(v.get("windows") for v in details.values()) else "仅供人工复核")


def sections(r):
    yield "任务",r["task"]+" · "+r["plan"]["goal"]
    yield "范围",f"{len(r['scopes'])} 份文件，{r['assets']} 台机组，证据受限 {len(r['missing'])} 项"
    yield "口径",r["rule"]
    yield "限制",r["limit"]
    yield "建议",r["recommendation"]
    if r["comparison"]:
        yield "共同箱",json.dumps(r["comparison"].get("summary",r["comparison"]),ensure_ascii=False)
    for s in r["scopes"]:
        yield s["dataset_id"],f"{s['asset_id']} 号 · {s['start']} 至 {s['end']}（默认分析段）"
        for l in r["lines"]:
            if l["file"]!=s["dataset_id"]:continue
            yield l["ref"],l["label"]+" · "+l["text"]
            for w in r["details"][l["ref"]].get("windows",[]):
                yield "偏低区间",w["start"]+" 至 "+w["last"]+f" · {w['samples']} 格"


def bars(r):
    return [(l["file"],len(r["details"][l["ref"]]["windows"])) for l in r["lines"]
            if "windows" in r["details"][l["ref"]]]


def export(r,kind):
    if kind=="csv":
        f=io.StringIO(newline="")
        w=csv.writer(f)
        w.writerow(["section","text_or_json"])
        w.writerows(sections(r))
        for key,v in r["details"].items():
            for name,val in v.items():
                for item in val if isinstance(val,list) else [val]:
                    w.writerow([key+"/"+name,json.dumps(item,ensure_ascii=False)])
        return f.getvalue().encode("utf-8-sig")
    chart=bars(r)
    high=max([1]+[n for _,n in chart])
    if kind=="html":
        h='<meta charset="utf-8"><style>body{font:16px/1.65 Microsoft YaHei;margin:5%;color:#193951}b{color:teal}p{overflow-wrap:anywhere}</style><h1>历史复核报告</h1>'
        h+='<a href="http://127.0.0.1:8765/?mode=reports#'+r["task"]+'">定位原任务</a>'
        if chart:h+="<h3>持续偏低段数</h3>"
        for k,n in chart:h+=f'<div>{k}　<meter value="{n}" max="{high}"></meter> {n}</div>'
        return (h+"".join(f"<p><b>{escape(k)}</b>　{escape(v)}</p>" for k,v in sections(r))).encode()
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    import os
    font="SCADAHei"
    pdfmetrics.registerFont(TTFont(font,str(Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts/simhei.ttf")))
    stream=io.BytesIO()
    c=Canvas(stream,pagesize=(595,842))
    def header():
        c.setFillColorRGB(.07,.22,.33)
        c.setFont(font,17)
        c.drawString(40,788,"SCADA    /    历史复核报告")
        c.setFont(font,10)
        c.drawRightString(550,788,str(c.getPageNumber()))
        return 750
    def wrap(text):
        # 中文句子通常无空格，按嵌入字体的实际字宽折行，长引用也不会越过右边距。
        line=""
        width=0
        for ch in text:
            size=pdfmetrics.stringWidth(ch,font,10)
            if line and (width+size>490 or ch=="\n"):
                yield line
                line=""
                width=0
            if ch!="\n":
                line+=ch
                width+=size
        if line:yield line
    y=header()
    for key,msg in sections(r):
        for j,part in enumerate(wrap(msg)):
            if y<80:c.showPage();y=header()
            c.setFillColorRGB(.02,.4,.38)
            if j==0:c.drawString(40,y,key);y-=15
            c.setFillColorRGB(.1,.2,.3)
            c.drawString(48,y,part);y-=17
        y-=5
    if chart:
        c.showPage();y=header()
        c.drawString(40,y,"持续偏低段数");y-=25
        for uid,n in chart:
            if y<40:c.showPage();y=header()
            c.drawString(40,y,uid)
            c.rect(100,y,390*n/high,8,stroke=0,fill=1)
            c.drawString(510,y,str(n));y-=17
    c.save()
    return stream.getvalue()
