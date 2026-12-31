"""在已启动的本机工作台上验收。每次在新目录写入原始观测、截图与逐项状态。"""
from collections import Counter
from datetime import datetime
import io
import json
import os
import subprocess
import unittest

from src.paths import PROJECT
from src.scada.catalog import Catalog, audit
from src.scada.readers import digest
from .test_scada import Scada, OBS, file_hash


def versions(c):
    source=[*PROJECT.glob("src/scada/*.py"),*PROJECT.glob("src/review_web/*.py"),
            *PROJECT.glob("scada_tests/*.py"),*PROJECT.glob("frontend/src/scada/*"),
            *PROJECT.glob("frontend/tests/scada.cjs"),PROJECT/"frontend/src/scada.ts",
            PROJECT/"frontend/index.html",PROJECT/"frontend/vite.config.ts"]
    code={p.relative_to(PROJECT).as_posix():file_hash(p) for p in sorted(source)}
    data={k:d["data_version"] for k,d in c.data_by_id.items()}
    history={k:v["version"] for k,v in c.archives.items()}
    return dict(code_version=digest(code),data_version=digest([data,history]),
                code_files=code,datasets=data,archive_versions=history)


def main():
    root=PROJECT/"reports/scada"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    print("验收目录",root,flush=True)
    c=Catalog()
    stats=audit(c,root)
    version=versions(c)
    def save(file,data):
        (root/file).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    save("versions.json",version)
    cases=[x for x in json.loads((PROJECT/"WIND_SCADA_ACCEPTANCE.json").read_text(encoding="utf-8-sig"))["cases"]
           if x["stage"] in ("M0","M1")]
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Scada)
    names=[t.id() for t in suite]
    output=io.StringIO()
    result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    (root/"unittest.txt").write_text(output.getvalue(),encoding="utf-8")
    print(output.getvalue(),flush=True)
    failed={t.id():msg.splitlines()[-1] for t,msg in result.failures+result.errors}
    skipped={t.id():msg for t,msg in result.skipped}
    save("observations.json",OBS)
    try:
        process=subprocess.run(["node","frontend/tests/scada.cjs"],cwd=PROJECT,
                               env={**os.environ,"SCADA_PROOF":str(root)},timeout=180,
                               stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding="utf-8",errors="replace")
        output=process.stdout
        browser_ok=process.returncode==0 and (root/"browser.json").exists()
        browser_status="pass" if browser_ok else "fail"
    except (OSError,subprocess.TimeoutExpired) as e:
        browser_status="blocked" if isinstance(e,OSError) else "fail"
        output=type(e).__name__
    print(output,flush=True)
    (root/"browser.txt").write_text(output,encoding="utf-8")
    rows=[]
    for case in cases:
        key=case["id"]
        method=next(k for k in names if ".test_"+key.replace("-","_")+"_" in k)
        status="pass" if key in OBS else "not_run"
        reason=None
        evidence=["unittest.txt","observations.json","catalog.json"]
        if method in failed:
            status,reason="fail",failed[method]
        elif method in skipped:
            status,reason="blocked",skipped[method]
        elif key not in OBS:
            reason="无相应临时视图或真实测试记录"
        if key=="M1-11":
            method+=" + frontend/tests/scada.cjs"
            evidence+=["browser.txt"]
            if browser_status!="pass":
                reason="浏览器检查未完成，见 browser.txt"
                status=browser_status
            else:
                evidence+=["browser.json","desktop-linked.png","mobile-linked.png","desktop-evidence.csv",
                           "mobile-evidence.csv","desktop-evidence.json","mobile-evidence.json"]
        if (key=="M1-08" and "58" not in c.archives or key=="M1-10" and "49" not in c.archives
                or key=="M1-09" and "C-36" not in c.data_by_id):
            status,reason="blocked","缺少对应的 C 场真实归档或时序"
        rows.append(dict(id=key,title=case["title"],status=status,test_or_steps=method,
                         observed=OBS.get(key),evidence_path=evidence,reason=reason,
                         code_version=version["code_version"],data_version=version["data_version"]))
    counts=Counter(x["status"] for x in rows)
    counts={s:counts[s] for s in ("pass","fail","blocked","not_run")}
    save("acceptance.json",dict(counts=counts,summary=stats,tests=result.testsRun,browser=browser_status,cases=rows))
    lines=["# SCADA 工作台验收 · M0 与 M1","",f"用例 {counts}","",
           "代码及输入指纹见 [versions.json](versions.json)，原始观测见 [observations.json](observations.json)。",
           "桌面与窄屏的拖选、追问及导出复算见 [browser.txt](browser.txt)。","","| 用例 | 检查 | 状态 | 验证位置 |","|---|---|---|---|"]
    lines.extend(f"| {r['id']} | {r['title']} | {r['status']} | {r['test_or_steps']} |" for r in rows)
    (root/"RESULTS.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    print(counts,flush=True)
    return int(counts["pass"]!=len(cases) or not result.wasSuccessful())


if __name__=="__main__":
    raise SystemExit(main())
