"""PowerShell -Action Profiles 一次运行一个独立目录，保留失败证据。"""
import io
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import traceback
import unittest

from .m3_batch import save,start,PROJECT,backend
from .m5_experiment import run
from .m5_verify import verify
from .test_m5 import M5,OBS
from src.scada.virtual_sensor import VERSION
from src.scada.profiles import VERSION as PROFILE_VERSION
from src.scada.readers import digest


def main():
    out=start("m5")
    stages=[
        ("M5-01","共同箱、交换、互斥、单位与状态","test_01",["comparison.json","bins.csv","observations.json"]),
        ("M5-02","四种遮挡、真值扰动、别名与整通道","test_02",["models.json","metrics.csv","observations.json"]),
        ("M5-03","整行缺测、事件 36 和原始文件保护","test_03",["raw-before.json","raw-after.json","observations.json"]),
        ("M5-API","权限、缓存、取消、重启与 SSE 续传","test_04",["unittest.txt","observations.json"]),
        ("M5-UI","Edge 桌面与手机宽度","browser",["browser.json","desktop-profiles.png","mobile-virtual.png"]),
        ("M5-CSV","逐格复算与分类汇总","verify",["recomputed.json","truth.csv","estimates.csv"])]
    state={key:"not_run" for _,_,key,_ in stages}
    error=None
    step="tests"
    version=None
    try:
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(M5)
        names=[x.id() for x in suite]
        log=io.StringIO()
        result=unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
        (out/"unittest.txt").write_text(log.getvalue(),"utf8")
        print(log.getvalue()[-1200:],flush=True)
        save(out,"observations.json",OBS)
        failed=[x.id() for x,_ in result.errors+result.failures+result.skipped]
        for _,_,key,_ in stages[:4]:
            state[key]="pass" if result.testsRun==len(names) and not any(key in n for n in failed) else "fail"
        assert result.wasSuccessful() and not result.skipped and result.testsRun==len(names)
        step="browser"
        with TemporaryDirectory() as tmp,backend(Path(tmp)) as (c,_):
            with (out/"browser.log").open("xb") as log:
                subprocess.run(["node","frontend/tests/m5.cjs",f"http://127.0.0.1:{c.base_url.port}/",str(out)],
                               cwd=PROJECT,stdout=log,stderr=subprocess.STDOUT,timeout=360,check=True)
        screens=json.loads((out/"browser.json").read_text("utf8"))
        for key in ("desktop","mobile"):
            assert not screens[key]["issues"] and screens[key]["sse"]>0
        state[step]="pass"
        print("Edge OK",flush=True)
        step="verify"
        run(out)
        version=digest(json.loads((out/"raw-before.json").read_text("utf8")))
        proof=verify(out)
        save(out,"recomputed.json",proof)
        print(proof,flush=True)
        state[step]="pass"
    except Exception as exc:
        error=type(exc).__name__
        if step in state:state[step]="fail"
        if step=="verify":state["test_03"]="fail"
        (out/"failure.txt").write_text(traceback.format_exc(),"utf8")
        raise
    finally:
        cases=[]
        for ident,title,key,files in stages:
            status=state[key]
            cases.append(dict(id=ident,status=status,test_or_steps=title,observed=(
                proof if key=="verify" and status=="pass" else
                {k:screens[k]["sse"] for k in screens} if key=="browser" and status=="pass" else
                [n for n in names if key in n] if status=="pass" else None),
                reason=error if status!="pass" else None,evidence_path=[x for x in files if (out/x).is_file()],
                code_version={"profiles":PROFILE_VERSION,"virtual":VERSION},data_version=version))
        counts={s:sum(row["status"]==s for row in cases) for s in ("pass","fail","blocked","not_run")}
        save(out,"acceptance.json",dict(cases=cases,counts=counts))
        print(counts,flush=True)


if __name__=="__main__":
    main()
