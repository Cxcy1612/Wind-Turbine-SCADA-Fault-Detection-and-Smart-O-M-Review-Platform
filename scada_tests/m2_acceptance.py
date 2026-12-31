"""M2.1/2.2 验收入口。任务书和历史验收目录只读，状态取自本轮测试。"""
from collections import Counter
from datetime import datetime
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from urllib.parse import urlsplit

from src.paths import PROJECT
from src.scada.catalog import Catalog
from src.scada.readers import digest
from .acceptance import versions, file_hash
from .test_jobs import Jobs, OBS
from .test_governance import Governance
from .m2_restart import verify


def main():
    root = PROJECT/"reports"/"scada"/datetime.now().strftime("%Y%m%d_%H%M%S_%f_jobs")
    root.mkdir(parents=True)
    print("验收目录", root, flush=True)

    def save(name, value):
        (root/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")

    version = versions(Catalog().scan())
    for path in ["src/agent/turns.py","src/agent/governance.py","src/agent/isolation.py",
                 "src/agent/executor.py","src/agent/llm_graph.py","src/agent/graph.py","frontend/tests/jobs.cjs",
                 "frontend/tests/stream.cjs","run_review_web.ps1","requirements-review.txt"]:
        version["code_files"][path] = file_hash(PROJECT/path)
    version["code_version"] = digest(version["code_files"])
    save("versions.json",version)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Jobs)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(Governance))
    names = [t.id() for t in suite]
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
    (root/"unittest.txt").write_text(log.getvalue(),encoding="utf8")
    print(log.getvalue(),flush=True)
    issues = {t.id():"fail" for t,_ in result.errors+result.failures}
    issues.update({t.id():"blocked" for t,_ in result.skipped})
    try:
        OBS["restart"]=verify()
        save("restart.json",OBS["restart"])
    except Exception as exc:
        OBS["restart_error"]=type(exc).__name__
    save("observations.json",OBS)
    url=os.getenv("SCADA_URL","http://127.0.0.1:8765/")
    if urlsplit(url).hostname not in {"localhost","127.0.0.1"}:
        raise ValueError("本地验收仅允许回环地址")
    try:
        browser=subprocess.run(["node","frontend/tests/jobs.cjs"], cwd=PROJECT,
            env=dict(os.environ,SCADA_URL=url,SCADA_PROOF=str(root)), capture_output=True, timeout=240)
        (root/"browser.txt").write_bytes(browser.stdout+browser.stderr)
        browser_ok=browser.returncode==0 and (root/"jobs.json").is_file()
    except (OSError,subprocess.TimeoutExpired) as e:
        (root/"browser.txt").write_text(type(e).__name__,encoding="utf8")
        browser_ok=False
    print("浏览器",browser_ok,"重启",OBS.get("restart",OBS.get("restart_error")),flush=True)
    cases = json.loads((PROJECT/"WIND_SCADA_ACCEPTANCE.json").read_text(encoding="utf-8-sig"))["cases"]
    rows=[]
    for c in cases:
        if c["stage"]!="M2":
            continue
        key=c["id"]
        methods=[n for n in names if key.replace("-","_") in n]
        evidence=["unittest.txt","observations.json"]
        status="pass" if methods else "not_run"
        reason=None
        if key=="M2-05":
            methods+=["scada_tests.m2_restart.verify","frontend/tests/jobs.cjs"]
            if "restart" not in OBS or not browser_ok:
                status,reason="fail","真实进程或页面恢复验收未完成"
            else:
                evidence+=["restart.json","jobs.json","desktop-complete.png","mobile-complete.png"]
        observed={"01":["parallel","llm_mock"],"02":["ownership"],"03":["governance"],"04":["cancel","timeout_process","cancel_process","lease_recovery","tool_sse","agent_restart"],
                  "05":["recovered","restart"],"06":["data_invalidation"]}[key[-2:]]
        for method in methods:
            if method in issues:
                status,reason=issues[method],"详见 unittest.txt"
        rows.append(dict(id=key,title=c["title"],status=status,test_or_steps=methods,
            observed={k:OBS.get(k) for k in observed},evidence_path=evidence,reason=reason,
            code_version=version["code_version"],data_version=version["data_version"]))
    counts=Counter(r["status"] for r in rows)
    counts={k:counts[k] for k in ("pass","fail","blocked","not_run")}
    save("acceptance.json",dict(cases=rows,counts=counts,tests=result.testsRun,browser=browser_ok,
          failures=len(result.failures)+len(result.errors),skips=len(result.skipped)))
    lines=["# M2 完整验收","",str(counts),"","| 用例 | 项目 | 状态 | 说明 |","|---|---|---|---|"]
    lines += [f"| {r['id']} | {r['title']} | {r['status']} | {r['reason'] or '见验收记录及运行观测'} |" for r in rows]
    lines+=["","[验收记录](acceptance.json) · [运行观测](observations.json) · [单元测试](unittest.txt) · [浏览器](browser.txt)",
            "","M2-05 覆盖真进程退出、任务接管、Last-Event-ID 补发和浏览器刷新。详见 restart.json。"]
    (root/"RESULTS.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    print(counts,flush=True)
    return int(not result.wasSuccessful() or counts["pass"]!=6 or result.skipped or not browser_ok)


if __name__=="__main__":
    raise SystemExit(main())
