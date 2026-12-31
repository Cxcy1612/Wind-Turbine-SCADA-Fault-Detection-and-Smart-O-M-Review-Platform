"""M0/M1 回归。所有扰动均针对真实记录的临时投影、内存副本或临时目录。"""
import csv
from collections import Counter,defaultdict
from copy import deepcopy
from datetime import timedelta
import hashlib
from io import StringIO
import json
import math
from pathlib import Path
import shutil
import socket
from statistics import median
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.review_web.app import create_app
from fastapi.testclient import TestClient
from src.paths import PROJECT, CARE_ROOT
from src.scada.catalog import Catalog
from src.scada.analysis import calculate, Rules, low_runs, build_power_curve, analyze_power_gap
from src.scada.readers import read_projection, project_file, timestamp
from src.scada.service import preview
from src.scada.history import History,TOOLS
from src.evidence.repository import Repository, FILES

SID="scada-session-01"
ROOT="/api/scada/"
OBS={}


def outcome(case, **facts):
    OBS[case]=facts


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def request(d,**changes):
    data={k:d[k] for k in ("farm_id","dataset_id","asset_id","event_id","data_version")}
    data.update(session_id=SID,start=d["default_start"],end=d["default_end"])
    return dict(data,**changes)


def raw_file(folder,d,rows):
    # 写入独立目录，保留本机真实测量和原始划分，仅选工作台的必要列。
    dest=folder/CARE_ROOT.relative_to(PROJECT)
    farm=dest/("Wind Farm "+d["farm_id"])
    (farm/"datasets").mkdir(parents=True,exist_ok=True)
    shutil.copyfile(CARE_ROOT/"README.md",dest/"README.md")
    for f in ("feature_description.csv","event_info.csv"):
        shutil.copyfile(CARE_ROOT/farm.name/f,farm/f)
    path=farm/"datasets"/(d["event_id"]+".csv")
    with path.open("w",newline="",encoding="utf-8") as stream:
        w=csv.writer(stream,delimiter=";")
        w.writerow(["time_stamp","asset_id","id","train_test","status_type_id",d["schema"]["wind"],d["schema"]["power"]])
        for t,s,v,p,part,key,_ in rows:
            w.writerow([t,d["asset_id"],key,part,s,v,p])
    return path


class Scada(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat=Catalog().scan()
        cls.client=TestClient(create_app())
        cls.ds=cls.cat.data_by_id
        cls.d=cls.ds["C-1"]
        cls.rows=read_projection(cls.d)

    def post(self,route,body):
        r=self.client.post(ROOT+route,json=body)
        self.assertEqual(r.status_code,200,r.text[:150])
        return r.json()

    def analyze(self,uid,**kw):
        return self.post("analysis",request(self.ds[uid],**kw))

    def ask(self,r,q,**kw):
        ans=self.post("chat",dict(task_id=r["task_id"],session_id=SID,query=q,**kw))
        self.assertTrue(ans["validated"])
        self.assertEqual(ans["scope"],r["scope"])
        self.assertTrue(set(ans["citations"])<=set(r["evidence_ids"]))
        return ans

    def archive(self,k):
        return self.post("history",dict(session_id=SID,farm_id="C",event_id=k))

    def test_M0_01_local_only(self):
        # Windows 的 asyncio 自唤醒 socketpair 必须能连接回环，仅拒绝外联。
        connect=socket.socket.connect
        denied=[]
        def local(sock,address):
            if address[0] not in ("127.0.0.1","::1"):
                denied.append(address[0])
                raise AssertionError("external network request")
            return connect(sock,address)
        with patch.object(socket.socket,"connect",local):
            r=self.client.get(ROOT+"datasets").json()
            self.assertEqual(r["summary"]["scanned"],len(list(CARE_ROOT.glob("Wind Farm */datasets/*.csv"))))
            self.assertEqual(r["summary"]["readable"],len(r["datasets"]))
            self.assertEqual(self.analyze("C-1")["scope"]["data_version"],self.d["data_version"])
        self.assertEqual(denied,[])
        self.assertNotIn("event_label",json.dumps(r))
        outcome("M0-01",**r["summary"])

    def test_M0_02_independent_sources(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            c=TestClient(create_app(root=root))
            empty=c.get(ROOT+"datasets").json()
            self.assertEqual(empty["summary"]["scanned"],0)
            self.assertEqual(empty["availability"],"unavailable")
            self.assertIn("MISSING_RAW",empty["reason_codes"])
            raw_file(root,self.d,self.rows)
            only=c.get(ROOT+"datasets").json()
            self.assertEqual(only["summary"]["power"],1)
            self.assertEqual(only["summary"]["archive_events"],0)
            v=c.post(ROOT+"analysis",json=request(only["datasets"][0])).json()
            self.assertIsNotNone(v["values"]["relative_gap"])
            cat=Catalog()
            cat.data=root/"missing"
            old=cat.scan().summary()
            self.assertGreater(old["archive_events"],0)
            self.assertEqual(old["forecast_data"]+old["readable"]+old["power"],0)
            self.assertTrue(all(cat.archives["58"]["cards"].values()))
            outcome("M0-02",empty=empty["availability"],raw_power=only["summary"]["power"],archive_only=old)

    def test_M0_03_time_unverified(self):
        original=History.record
        def shifted(h,k):
            r=original(h,k)
            if k=="58":
                ae=r["cards"][TOOLS[-1]]
                for key in ("data_start","data_end"):
                    ae[key]=(timestamp(ae[key])+timedelta(hours=3)).isoformat()
            return r
        self.assertTrue(self.ds["C-58"]["aligned"])
        with patch.object(History,"record",shifted):
            alt=Catalog().scan().data_by_id["C-58"]
        self.assertFalse(alt["aligned"])
        self.assertEqual(alt["alignment_code"],"TIME_UNVERIFIED")
        cr=dict(self.ds["C-58"],crc32="unverified")
        self.assertFalse(self.cat.history.aligned(cr,self.cat.archives["58"]))
        with patch.object(History,"aligned",return_value=False):
            mock=TestClient(create_app())
            hh=mock.post(ROOT+"history",json=dict(session_id=SID,farm_id="C",event_id="58")).json()
            self.assertFalse(hh["overlay_allowed"])
            self.assertIsNone(hh["scope"]["dataset_id"])
            self.assertIn("时间轴未核实","".join(hh["limitations"]))
        outcome("M0-03",shift_hours=3,result=alt["alignment"],overlay=hh["overlay_allowed"])

    def test_M0_04_duplicates_gaps(self):
        src=CARE_ROOT/"Wind Farm C/datasets/1.csv"
        before=file_hash(src)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            rr=deepcopy(self.rows[:32])
            del rr[12:15]
            rr.extend([rr[2],list(rr[6])])
            rr[-1][3]=str(float(rr[-1][3])+1)
            p=raw_file(root,self.d,rr)
            records=[Catalog(root,root/".cache").scan(refresh=True).data_by_id["C-1"] for _ in range(2)]
            self.assertEqual(records[0],records[1])
            d=records[0]
            self.assertEqual((d["duplicates"],len(d["conflicts"]),d["missing_rows"],d["observed"]),(1,1,3,28))
            self.assertNotIn(d["conflicts"][0],[r[0] for r in read_projection(d,root/".cache")])
            self.assertTrue(d["unknown_tail"])
        self.assertEqual(file_hash(src),before)
        outcome("M0-04",sha256=before,duplicates=d["duplicates"],conflicts=d["conflicts"],missing=d["missing_rows"],repeated=True)

    def test_M0_05_unknown_status(self):
        r=self.analyze("A-0")
        self.assertIn("STATUS_UNVERIFIED",r["reason_codes"])
        self.assertIsNone(r["values"]["relative_gap"])
        self.assertTrue(any(s["code"].startswith("raw_") for s in r["values"]["states"]))
        with TemporaryDirectory() as f:
            root=Path(f)
            p=raw_file(root,self.d,self.rows[:150])
            p.write_text(p.read_text().replace("status_type_id","unknown_column"),encoding="utf-8")
            d=Catalog(root,root/"cache").scan().data_by_id["C-1"]
            self.assertFalse(d["status_verified"])
            v,_=calculate(d,read_projection(d,root/"cache"),d["start"],d["end"])
            self.assertEqual(v["counts"]["valid_state0"],0)
            self.assertEqual(v["counts"]["excluded"],{"state_unknown":150})
        outcome("M0-05",a_codes=[s["code"] for s in r["values"]["states"]],unknown=v["counts"]["expected"])

    def test_M1_01_reference_isolation(self):
        d=self.d
        a,b=d["default_start"],d["default_end"]
        changed=deepcopy(self.rows)
        for row in changed:
            if a<=row[0]<b and row[3]:
                row[3]=str(float(row[3])+.037)
        original,_=calculate(d,self.rows,a,b)
        other,_=calculate(d,changed,a,b)
        self.assertEqual(original["reference"],other["reference"])
        self.assertNotEqual(original["values"]["relative_gap"],other["values"]["relative_gap"])
        outcome("M1-01",bins=other["counts"]["valid_bins"],before=original["values"]["relative_gap"],after=other["values"]["relative_gap"])

    def test_M1_02_state_filter(self):
        details={}
        for uid in ("B-2","C-1"):
            d=self.ds[uid]
            raw=read_projection(d)
            ref,grid=calculate(d,raw,d["default_start"],d["default_end"])
            check=defaultdict(list)
            for ts,s,v,p,part,_,_ in raw:
                if ts<d["default_start"] and part=="train" and s=="0" and v and p and float(v)>=0:
                    check[int(float(v)*2)].append(float(p))
            self.assertEqual(sum(map(len,check.values())),ref["reference"]["samples"])
            for k,points in check.items():
                b=ref["reference"]["bins"][k]
                self.assertEqual(len(points),b["samples"])
                if len(points)>=30:
                    self.assertAlmostEqual(median(points),b["p50"])
            self.assertFalse(any(p["gap"] is not None and p["state"]!="0" for p in grid))
            self.assertEqual(sum(ref["counts"]["excluded"].values())+ref["counts"]["comparable"],len(grid))
            details[uid]=ref["counts"]
        self.assertTrue(details["B-2"]["excluded"]["state_1"] and details["C-1"]["excluded"]["state_3"] and details["C-1"]["excluded"]["state_4"])
        outcome("M1-02",**details)

    def test_M1_03_grid_accounting(self):
        r=self.analyze("C-36")
        c=r["counts"]
        self.assertEqual(sum(s["count"] for s in r["values"]["states"]),c["expected"])
        self.assertAlmostEqual(sum(s["share"] for s in r["values"]["states"]),1)
        self.assertEqual(c["valid_state0"],sum(p["state"]=="0" and p["wind"]!=None and p["power"]!=None for p in r["points"]))
        self.assertAlmostEqual(r["coverage"],c["comparable"]/c["valid_state0"])
        missing=self.ds["C-36"]["gaps"][0]
        only=self.analyze("C-36",start=missing["start"],end=missing["end"])
        self.assertIsNone(only["coverage"])
        self.assertIn("NO_COMPARABLE_POINTS",only["reason_codes"])
        outcome("M1-03",counts=c,coverage=r["coverage"],missing_only=only["coverage"])

    def test_M1_04_sparse_and_near_zero(self):
        d=self.d
        few=self.analyze("C-1",reference_start=d["start"],reference_end=(timestamp(d["start"])+timedelta(hours=1)).isoformat())
        self.assertTrue(few["reference"]["bins"])
        self.assertTrue(all(b["p50"] is None for b in few["reference"]["bins"].values()))
        small=self.analyze("C-1",min_reference=2.)
        for r in (few,small):
            self.assertIsNone(r["values"]["relative_gap"])
            self.assertEqual(r["counts"]["comparable"],0)
            json.dumps(r,allow_nan=False)
        self.assertGreater(small["counts"]["excluded"]["near_zero"],0)
        outcome("M1-04",sparse=few["reason_codes"],near_zero=small["counts"])

    def test_M1_05_export_sign(self):
        facts={}
        for uid in ["C-1","B-2"]:
            r=self.analyze(uid)
            body=dict(session_id=SID,task_id=r["task_id"])
            csvdata=self.client.post(ROOT+"export/csv",json=body).content.decode("utf-8-sig")
            rows=list(csv.DictReader(StringIO(csvdata)))
            self.assertEqual(len(rows),r["counts"]["expected"])
            valid=[x for x in rows if not x["reason"]]
            self.assertEqual(len(valid),r["counts"]["comparable"])
            self.assertTrue(all(x["evidence_id"]==r["evidence"]["P"]["evidence_id"] for x in valid))
            ratio=100*sum(float(x["reference"])-float(x["power"]) for x in valid)/sum(float(x["reference"]) for x in valid)
            summary=self.post("export/json",body)
            self.assertAlmostEqual(ratio,summary["values"]["relative_gap"],places=9)
            self.assertEqual(summary["unit"]["power"],"原数据尺度")
            msg=self.ask(r,"同样风速下表现如何？")
            self.assertIn(f"{ratio:+.4f}%",msg["answer"])
            self.assertNotRegex(msg["answer"],"kW|元")
            facts[uid]=ratio
        self.assertLess(facts["C-1"]*facts["B-2"],0)
        outcome("M1-05",ratios=facts)

    def test_M1_06_contiguous(self):
        valid=[dict(time=x[0],below=True) for x in self.rows[:12]]
        self.assertFalse(low_runs(valid[:5]))
        self.assertEqual((low_runs(valid[:6])[0]["span_minutes"],low_runs(valid[:6])[0]["coverage_minutes"]),(50,60))
        for field,invalid in [("state","1"),("state","missing"),("power",None),("wind",6.)]:
            grid=[dict(time=x["time"],state="0",wind=2.,power=.1) for x in valid]
            grid[5][field]=invalid
            result=analyze_power_gap(self.d,grid,[],{"bins":{4:{"p50":.5,"p10":.2,"p90":.6}},"valid_bins":1,"reason_codes":[]})
            self.assertEqual([w["first"] for w in result["values"]["windows"]],[6])
        self.assertIsNone(low_runs(valid,period_known=False)[0]["coverage_minutes"])
        outcome("M1-06",five=0,six=1,span=50,coverage=60,broken_cases=4)

    def test_M1_07_independent_channels(self):
        def collect():
            r=self.archive("58")
            a=self.ask(r,"为什么结果不同？")
            p=self.analyze("C-58")
            ctx=self.ask(p,"同样风速下表现如何？")
            return [r["cards"],r["scope"],a["answer"],p["values"],ctx["answer"]]
        original=collect()
        before=Repository.index
        def changed(repo,key):
            index=before(repo,key)
            if key=="fusion":
                return {k:dict(v,integrated_final_status="normal",three_source_relationship="changed",
                               three_source_explanation="FORBIDDEN_NEW_EXPLANATION") for k,v in index.items()}
            return index
        with patch.object(Repository,"index",changed),patch("src.tools.get_event_evidence",side_effect=AssertionError):
            self.assertEqual(Repository().row("fusion","58")["three_source_relationship"],"changed")
            with patch.object(self,"client",TestClient(create_app())):
                new=collect()
                self.assertEqual(original,new)
                self.assertNotRegex(json.dumps(new,ensure_ascii=False),"FORBIDDEN|融合|Fusion|three_source")
        outcome("M1-07",unchanged=True,tools=list(TOOLS))

    def test_M1_08_archive58(self):
        r=self.archive("58")
        self.assertTrue(r["aligned"])
        off,st,ae=(r["cards"][key] for key in TOOLS)
        self.assertEqual(round(off["probability"]*100,2),19.38)
        self.assertEqual(st["count"],0)
        self.assertAlmostEqual(ae["lead_days"],8.17,places=2)
        e=ae["episodes"][0]
        self.assertEqual((e["span_hours"],e["windows"]),(6,7))
        text=self.ask(r,"为什么离线结果和提前预警看起来不一致？")["answer"]
        self.assertIn("不能据此确认",text)
        self.assertNotIn("持续 7 小时",text)
        outcome("M1-08",observed=text)

    def test_M1_09_gap36(self):
        r=self.analyze("C-36")
        gap=r["quality"]["gaps"][0]
        self.assertEqual(gap["missing"],144)
        self.assertEqual(timestamp(gap["end"])-timestamp(gap["start"]),timedelta(hours=24))
        self.assertTrue(all(p["power"] is None for p in r["points"] if gap["start"]<=p["time"]<gap["end"]))
        msg=self.ask(r,"这里是不是停机了整整一天？")["answer"]
        self.assertIn("缺测不能证明停机",msg)
        archive=self.archive("36")
        gap_answer=self.ask(archive,"缺口能说明停机吗？")
        self.assertIn("144",gap_answer["answer"])
        self.assertEqual(gap_answer["citations"],[archive["evidence"]["D0"]["evidence_id"]])
        outcome("M1-09",gap=gap,answer=msg,archive=gap_answer["answer"])

    def test_M1_10_no_alert49(self):
        r=self.archive("49")
        self.assertTrue(r["aligned"])
        ae=r["cards"][TOOLS[-1]]
        self.assertIs(ae["detected"],False)
        self.assertIsNone(ae["lead_days"])
        msg=self.ask(r,"没预警说明设备一定正常吗？")["answer"]
        self.assertIn("不能证明设备正常",msg)
        with patch.object(History,"get_early_warning",side_effect=ValueError):
            with patch.object(self,"client",TestClient(create_app())):
                absent=self.archive("49")
                self.assertIsNone(absent["cards"][TOOLS[-1]])
                self.assertIsNotNone(absent["cards"][TOOLS[0]])
                self.assertIn("不能判断是否检出",self.ask(absent,"有预警吗？")["answer"])
        outcome("M1-10",lead_days=ae["lead_days"],answer=msg,absent_is_null=True)

    def test_M1_11_linked_evidence(self):
        r=self.analyze("C-1")
        eid=r["values"]["windows"][0]["evidence_id"]
        a=self.ask(r,"为什么把这段标出来？",evidence_id=eid)
        self.assertIn(eid,a["citations"])
        self.assertIn("P10",a["answer"])
        full=self.analyze("C-1",start=self.rows[20000][0])
        self.assertLess(len(full["points"]),full["counts"]["expected"])
        stats,grid=calculate(self.d,self.rows,self.rows[20000][0],self.d["default_end"])
        self.assertEqual(full["counts"],stats["counts"])
        self.assertEqual(len(preview(grid)),len(full["points"]))
        outcome("M1-11",evidence=eid,grid=len(grid),plotted=len(full["points"]))

    def test_input_guard_and_stale_evidence(self):
        for change in [dict(asset_id="99"),dict(data_version="a"*64),dict(dataset_id="../58.csv"),dict(event_id="58"),
                       dict(end=self.d["start"]),dict(mode="future"),dict(start="2026-09-30T00:01:00"),
                       dict(min_samples=0),dict(path="secret"),dict(reference_end=self.d["default_end"])]:
            res=self.client.post(ROOT+"analysis",json=request(self.d,**change))
            self.assertIn(res.status_code,(409,422))
        a,b=self.analyze("C-1"),self.analyze("C-58")
        wrong=dict(task_id=b["task_id"],session_id=SID,query="原因",evidence_id=a["values"]["windows"][0]["evidence_id"])
        self.assertEqual(self.client.post(ROOT+"chat",json=wrong).status_code,422)
        for endpoint in ["chat","export/csv","export/json"]:
            body=dict(task_id=a["task_id"],session_id="other-session")
            if endpoint=="chat":body["query"]="状态"
            self.assertEqual(self.client.post(ROOT+endpoint,json=body).status_code,404)
        self.assertEqual(self.client.get(ROOT+"quality?dataset_id=../private").status_code,422)
