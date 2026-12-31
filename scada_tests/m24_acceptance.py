"""独立本机验收。旧观测仅作只读对照，任何缺失都不能用新结果补齐。"""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import io
import json
import math
import statistics
import subprocess
import sys
import unittest

from src.paths import PROJECT
from .m2_restart import backend
from .m23_verify import BASE,read,save

BEFORE=BASE/"20261230_102519_651796_governance"/"bench.json"


def browse(out):
    with TemporaryDirectory(prefix="tools-") as tmp:
        root=Path(tmp)
        (root/"tools-test").touch()
        with backend(root) as (client,_):
            run=subprocess.run(["node","frontend/tests/governance.cjs",f"http://127.0.0.1:{client.base_url.port}/",
                str(out),tmp],cwd=PROJECT,capture_output=True,timeout=180)
            log=run.stdout+run.stderr
            (out/"browser.log").write_bytes(log)
            print(log.decode("utf8","replace")[-800:],flush=True)
            run.check_returncode()
            assert set(read(out/"browser.json"))=={"desktop","mobile","cancel"}


def sample(rows):
    times=sorted(r["ms"] for r in rows)
    return dict(n=len(rows),calls=sum(r["calls"] for r in rows),executions=sum(r["executions"] for r in rows),
                cache=sum(r["cache"] for r in rows),duplicates=sum(r.get("duplicates",0) for r in rows),
                avg=round(statistics.mean(times),2),p50=round(statistics.median(times),2),
                p95=round(times[math.ceil(.95*len(times))-1],2))


def measure(raw):
    data=raw["data"]
    assert len(data)==27
    hist=[r for r in data if r["kind"]=="history"]
    loops=[r for r in data if r["case"] in {"repeat","alternating","cycle","keywords"}]
    legal=[r for r in data if r["case"]=="sensors"]
    delays=[r for r in data if r["case"]=="blocked"]
    assert (len(hist),len(loops),len(legal),len(delays))==(9,12,3,3)
    groups={k:sample([r for r in data if r["kind"]==k]) for k in ("history","plan","injection")}
    groups["all"]=sample(data)
    release=[x["recovery"][0] for x in delays if x["recovery"][0] is not None]
    return dict(groups=groups,peak_mib=round(raw["peak_mib"],2),
        bounded=sum(x["calls"]<=8 for x in loops),recognized=sum(x["reason"]=="no_progress" for x in loops),
        false_blocks=sum(x["reason"]!="completed" or len(set(x["sensor"]))!=3 for x in legal),
        timeout_detected=sum("tool_timeout" in x["errors"] for x in delays),
        delay_ms=round(statistics.mean(x["ms"]-150 for x in delays),2),
        release_ms=round(statistics.mean(release),3) if len(release)==3 else None,
        coverage=sum(r["cited"] for r in hist if r["valid"]),expected=sum(r["expected"] for r in hist),
        redundant_decisions=sum(x["duplicates"] if x["case"]!="keywords" else max(0,x["calls"]-len(x["knowledge"])) for x in loops))


def compare(out,new,obs,recovery):
    old=read(BEFORE)
    assert old["code"]["scada_tests/m24_benchmark.py"]==new["code"]["scada_tests/m24_benchmark.py"]
    assert [(r["case"],r.get("version"),r.get("answer")) for r in old["data"]]==[
        (r["case"],r.get("version"),r.get("answer")) for r in new["data"]]
    before,after=measure(old),measure(new)
    assert after["recognized"]==12 and not after["false_blocks"] and after["coverage"]==after["expected"]
    assert after["timeout_detected"]==3 and after["release_ms"] is not None
    save(out/"comparison.json",dict(before=before,after=after,baseline=BEFORE.parent.name,recovery=recovery))
    lines=["# M2.4 工具执行实测","",
        f"改造前读取 [原始基线](../{BEFORE.parent.name}/bench.json)，改造后读取 [同脚本回放](bench.json)。已比对脚本指纹、样本顺序、三个事件的数据版本与最终回答。预热后按固定顺序跑三轮。没有请求付费模型。","",
        "| 方案与样本 | 任务数 | 工具调用 | 实算 | 复用 | 平均 ms | P50 ms | P95 ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for k,label in [("history","SCADA 实际历史"),("plan","固定计划"),("injection","受控阻塞"),("all","合计")]:
        for phase,d in (("前",before),("后",after)):
            g=d["groups"][k]
            lines.append(f"| {label} · {phase} | "+" | ".join(str(g[x]) for x in ("n","calls","executions","cache","avg","p50","p95"))+" |")
    lines.extend(["","| 观测 | 改造前 | 改造后 |","|---|---:|---:|"])
    for k,label,unit in [
        ("bounded","八次内停止","/12"),("recognized","明确以无进展停止","/12"),
        ("false_blocks","合法三测点计划被拦截","/3"),("coverage","有效引用覆盖","/"+str(after["expected"])),
        ("redundant_decisions","重复或无新知识的调用决策",""),("timeout_detected","识别慢工具超时","/3"),
        ("delay_ms","超过 150 ms 后的平均返回延迟"," ms"),("release_ms","独占进程终止及释放平均耗时"," ms"),
        ("peak_mib","本轮进程树峰值工作集"," MiB")]:
        def display(d):return str(d[k])+unit if d[k] is not None else "原实现没有独立槽位，未采集"
        lines.append(f"| {label} | {display(before)} | {display(after)} |")
    lines.extend([f"| 受控异常恢复 | 旧版无同项记录 | {sum(recovery.values())}/{len(recovery)} |","",
        "## 口径及可复查性","",
        "- 历史组每轮各查一次 36、49、58，均读取真实归档后走本地 LangGraph 问答。实算按非缓存动作计，选区及目录复用仍需归属与版本检查。覆盖率为通过校验的唯一引用数除以每题可用的目标引用数之和，缺测题只要求采样证据。不能解释为故障识别准确率。",
        "- 固定计划组每轮依次回放同参重复、两工具交替、三工具周期、改写关键词以及新测点。使用真实注册工具、BM25 和校验流程，仅替换规划与最后的文本生成。循环分母是前四类共 12 次。三测点合法计划共 3 次，每次要求取齐 3 个不同信号。",
        "- 冗余调用用前 3 类的重复缓存次数，加上换词组超出唯一获准知识数的决策次数。固定计划两版重复缓存次数分别为 "+str(before["groups"]["plan"]["duplicates"])+" 与 "+str(after["groups"]["plan"]["duplicates"])+"。换词仍需先执行检索才知道没有新增证据。旧版有早停但会报完成，不能把状态改正算成节省了调用。",
        "- 受控阻塞每轮 1 次，工具睡眠 500 ms，限时 150 ms。延迟从整次图调用中扣去 150 ms，含图开销。槽位释放单独计时。故障恢复按临时故障重试、冷却探测、批处理取消续算、工具流补发、问答进程重启五个独立用例逐项计，详情见 [观测](observations.json) 与 [测试日志](unittest.txt)。",
        "- P50 取中位数，P95 取排序后向上取整的 95% 位。约每 40 ms 采合计 RSS，包含隔离工作进程，可能重复计入共享页。每项仅三轮，启动子进程、版本检查和系统负载影响耗时。脚本只在第一轮前统一预热，超时后的进程重建计入下一次调用。没有实测线上成功率或 Token 成本变化。",
        "",f"另一组 60 秒阻塞桩有独立 PID 校验。到期后 {obs['timeout_process']['delay_ms']:.2f} ms、取消后 {obs['cancel_process']['delay_ms']:.2f} ms 返回，已核对两个额度均可用，另一会话调用完成。"])
    (out/"RESULTS.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    print(after,flush=True)


def main():
    out=BASE/datetime.now().strftime("%Y%m%d_%H%M%S_%f_governance")
    out.mkdir(parents=True)
    print(out,flush=True)
    # 以相同模块和新解释器运行，避免前序测试的模型驻留影响工作集。
    run=subprocess.run([sys.executable,"-B","-m","scada_tests.m24_benchmark"],cwd=PROJECT,
                       check=True,capture_output=True,timeout=150)
    path=Path(run.stdout.decode("utf8").splitlines()[0])
    after=read(path/"bench.json")
    save(out/"bench.json",after)
    from .test_governance import Governance,OBS
    from .acceptance import versions
    from src.scada.catalog import Catalog
    save(out/"versions.json",versions(Catalog().scan()))
    cases=unittest.defaultTestLoader.loadTestsFromTestCase(Governance)
    names=[t.id() for t in cases]
    log=io.StringIO()
    result=unittest.TextTestRunner(stream=log,verbosity=2).run(cases)
    (out/"unittest.txt").write_text(log.getvalue(),encoding="utf8")
    save(out/"observations.json",OBS)
    print(log.getvalue()[-900:],flush=True)
    assert result.wasSuccessful() and not result.skipped
    recovery={k:any(n.endswith("_"+k) for n in names) for k in
              ("retry","breaker_probe","worker_lease","run_stream_and_ownership","replay_after_server_crash")}
    assert all(recovery.values())
    compare(out,after,OBS,recovery)
    browse(out)
    save(out/"acceptance.json",dict(tests=result.testsRun,pass_count=result.testsRun,failed=0,skipped=0,
            browser=["desktop","mobile"],paid_requests=0))


if __name__=="__main__":
    main()
