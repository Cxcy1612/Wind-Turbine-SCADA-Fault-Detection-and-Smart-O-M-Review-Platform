"""从项目根目录运行 run_review_web.ps1 -Action Forecast，不接触业务数据库。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import traceback
import unittest

from .m3_batch import run_batch,save,start,PROJECT,backend
from .test_forecast import Forecast,OBS

CASES={
    "M3-01":("冷、热缓存与未来遮蔽",("test_01_",),("observations.json","unittest.txt")),
    "M3-02":("目标时间与缺测",("test_01_","test_02_"),("observations.json","unittest.txt")),
    "M3-03":("同起点同尺度对照",("test_03_",),("splits.json","models.json","eligibility.csv","points.csv","recomputed.json")),
    "M3-04":("权限分流与回退",("test_01_","test_04_"),("observations.json","browser.json","desktop-rewind.png","mobile-reveal.png")),
}


def browser(folder):
    with TemporaryDirectory(prefix="m3-ui-") as tmp,backend(Path(tmp)) as (c,_):
        with (folder/"browser.log").open("xb") as stream:
            subprocess.run(["node","frontend/tests/forecast.cjs",f"http://127.0.0.1:{c.base_url.port}/",str(folder)],
                            cwd=PROJECT,stdout=stream,stderr=subprocess.STDOUT,timeout=330,check=True)
    proof=json.loads((folder/"browser.json").read_text("utf8"))
    for screen in ("desktop","mobile"):
        p=proof[screen]
        assert not p["errors"] and p["snapshots"][1]<p["snapshots"][0]
        original=OBS["raw_variants"]["original"]
        assert original["pred"]["points"]==p["forecast"]["points"]
        assert original["actual"]==p["revealed"]["scores"]
    save(folder,"demo-frozen.json",proof["desktop"]["forecast"])
    save(folder,"demo-revealed.json",proof["desktop"]["revealed"])


def main():
    out=start()
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Forecast)
    names=[t._testMethodName for t in suite]
    tests={name:"not_run" for name in names}
    marks={k:"not_run" for k in ("batch","browser")}
    current="unit"
    try:
        with (out/"unittest.txt").open("x",encoding="utf8") as f:
            run=unittest.TextTestRunner(stream=f,verbosity=2).run(suite)
        for name in names[:run.testsRun]:
            tests[name]="pass"
        for t,_ in run.failures+run.errors:
            tests[getattr(t,"_testMethodName","setUpClass")]="fail"
        for t,_ in run.skipped:
            tests[t._testMethodName]="blocked"
        save(out,"observations.json",OBS)
        print(tests,flush=True)
        if not run.wasSuccessful() or run.skipped:
            raise RuntimeError("M3 unit checks failed")
        current="batch"
        run_batch(out)
        marks[current]="pass"
        current="browser"
        browser(out)
        marks[current]="pass"
    except Exception as exc:
        marks[current]="blocked" if isinstance(exc,FileNotFoundError) else "fail"
        (out/"error.log").write_text(traceback.format_exc(),encoding="utf8")
        raise
    finally:
        cases=[]
        for k,(label,prefix,paths) in CASES.items():
            wanted=[name for name in names if name.startswith(prefix)]
            states=[tests[name] for name in wanted]
            if k=="M3-03":
                states+=[marks["batch"]]
            if k=="M3-04":
                states+=[marks["browser"]]
            status=next((s for s in ("fail","blocked","not_run") if s in states),"pass")
            cases.append(dict(id=k,title=label,tests=wanted,status=status,evidence=[p for p in paths if (out/p).is_file()]))
        counts={s:sum(r["status"]==s for r in cases) for s in ("pass","fail","blocked","not_run")}
        save(out,"acceptance.json",dict(cases=cases,counts=counts,tests=tests,steps=marks))
        print(counts,flush=True)
    from .m3_report import report
    report(out)


if __name__=="__main__":
    main()
