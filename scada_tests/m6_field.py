"""在临时业务库运行全场复核，独立按明细重建偏低段及比较百分数。"""
from .m3_batch import start,save
from .m2_restart import data_frames,TemporaryDirectory,Path,backend,uuid4
from datetime import datetime
from collections import Counter
import csv,math


def run():
    out=start("review")
    with TemporaryDirectory() as folder,backend(Path(folder)) as (c,_):
     t=c.post("review/session",json={}).raise_for_status().json()["thread_id"]
     h={"X-Thread-ID":t}
     j=c.post("review/jobs",headers=h,json=dict(dataset_id="C-1",query="综合分析C场全部机组同风速持续出力偏低时段，相似走势及三路检测",key=uuid4().hex,architecture="multi")).raise_for_status().json()
     k=j["task_id"]
     print(len(j["files"]),k,flush=True)
     with c.stream("GET","jobs/"+k+"/events",headers=h) as stream:
      for e in data_frames(stream):
       if e['failed']:print(e,flush=True);break
       if e['completed']%15==0 and e["event_type"]=="progress":print(e["completed"],flush=True)
     print(c.get("jobs/"+k,headers=h).json()["status"],flush=True)
     path="review/reports/"+k
     r=c.get(path,headers=h).raise_for_status().json()
     print(len(r['lines']),r['missing'][:5],flush=True)
     save(out,'report.json',r)
     for fmt in ['html','pdf','csv']:
      data=c.get(path+"/"+fmt,headers=h).raise_for_status().content
      (out/("review."+fmt)).write_bytes(data)
      print(fmt,len(data),flush=True)
    from src.scada.review_report import sections
    with (out/"review.csv").open(encoding="utf-8-sig") as f:
        exported=list(csv.reader(f))
    expected=list(map(list,sections(r)))
    assert exported[1:1+len(expected)]==expected
    html=(out/"review.html").read_text("utf8")
    assert (out/"review.pdf").read_bytes().startswith(b"%PDF")
    count=0
    status=Counter(l["status"] for l in r["lines"])
    assert status["failed"]==0
    for spec in r["scopes"]:
        uid=spec["dataset_id"]
        v=r["details"][uid+"/analyze_power_gap"]
        if v["gap_pct"] is not None:
            assert math.isclose(v["gap_pct"],100*v["deficit"]/v["reference"])
        runs=[]
        for ts,p,low,mid,wind in v["points"]:
            assert p<low
            if not runs or (datetime.fromisoformat(ts)-datetime.fromisoformat(runs[-1][-1])).total_seconds()!=600:
                runs.append([])
            runs[-1].append(ts)
        assert [(g[0],g[-1],len(g)) for g in runs if len(g)>=6]==[(w["start"],w["last"],w["samples"]) for w in v["windows"]]
        count+=len(v["windows"])
        assert uid+"/analyze_power_gap" in html
    result=dict(files=len(r["scopes"]),assets=r["assets"],status=status,windows=count,export_rows=len(expected))
    save(out,"recomputed.json",result)
    print(result)


if __name__=="__main__":run()
