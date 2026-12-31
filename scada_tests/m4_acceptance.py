"""M4 单命令离线验收。仅在临时工作库写入业务任务。"""
from pathlib import Path
import json
import subprocess
from tempfile import TemporaryDirectory
import traceback
import unittest

from .m3_batch import start,save,PROJECT,backend
from .test_similarity import Similarity,OBS
from .m4_experiment import run

CASES=[
 ("M4-01","时间隔离、连续性与独立 DTW 校验","test_01",["eligibility.csv","violations.json","observations.json"]),
 ("M4-02","固定候选与扰动复测","test_02",["observations.json"]),
 ("M4-03","无更早候选","test_03",["observations.json","unittest.txt"]),
 ("M4-API","会话归属、持久化、任务恢复","test_04",["observations.json","unittest.txt"]),
 ("M4-UI","Edge 宽屏与窄屏","browser",["browser.json","desktop-overlay.png","mobile-follow.png"]),
 ("M4-EXP","M3 误差及 M4 配对实验","experiment",["policy.json","m3_errors.csv","metrics.csv","performance.csv"])]


def main():
    out=start("m4")
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Similarity)
    names=[t._testMethodName for t in suite]
    tests={k:"not_run" for k in names}
    tests.update(browser="not_run",experiment="not_run")
    stage="test"
    try:
        with (out/"unittest.txt").open("x",encoding="utf8") as stream:
            result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
        for t in names[:result.testsRun]:
            tests[t]="pass"
        for t,_ in result.failures+result.errors:
            tests[t._testMethodName]="fail"
        for t,_ in result.skipped:
            tests[t._testMethodName]="blocked"
        save(out,"observations.json",OBS)
        print(tests,flush=True)
        if not result.wasSuccessful() or result.skipped:
            raise RuntimeError("请检查 unittest.txt")
        stage="browser"
        with TemporaryDirectory() as tmp,backend(Path(tmp)) as (client,_):
            with (out/"browser.log").open("xb") as log:
                subprocess.run(["node","frontend/tests/similarity.cjs",f"http://127.0.0.1:{client.base_url.port}/",str(out)],
                               cwd=PROJECT,stdout=log,stderr=subprocess.STDOUT,timeout=270,check=True)
        screens=json.loads((out/"browser.json").read_text("utf8"))
        for key in ("desktop","mobile"):
            assert not screens[key]["issues"] and screens[key]["first"]["frozen"]==OBS["initial_hash"]
            assert screens[key]["sse"]>0
        tests[stage]="pass"
        print("Edge OK",flush=True)
        stage="experiment"
        run(out)
        tests[stage]="pass"
    except Exception as exc:
        if stage!="test":
            tests[stage]="blocked" if isinstance(exc,FileNotFoundError) else "fail"
        (out/"error.txt").write_text(traceback.format_exc(),encoding="utf8")
        raise
    finally:
        cases=[]
        for key,title,prefix,evidence in CASES:
            group={k:v for k,v in tests.items() if k.startswith(prefix)}
            status=next((s for s in ["fail","blocked","not_run","pass"] if s in group.values()),"not_run")
            if key=="M4-01" and status=="pass" and tests["experiment"]!="pass":
                status=tests["experiment"]
            cases.append(dict(id=key,title=title,tests=group,status=status,evidence=evidence))
        counts={s:sum(c["status"]==s for c in cases) for s in ["pass","fail","blocked","not_run"]}
        save(out,"acceptance.json",dict(cases=cases,counts=counts))
        print(counts,flush=True)
    from .m4_manifest import manifest
    manifest(out)
    from .m4_report import render
    render(out)


if __name__=="__main__":
    main()
