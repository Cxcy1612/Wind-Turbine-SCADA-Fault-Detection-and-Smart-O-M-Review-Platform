"""Agent 独立验收。远端仅能由明确指定 --live 的两个有限任务集启用。"""
import argparse
from collections import Counter
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from diagnose_last_run import describe, diagnose, new_folder, save
from evaluate_phase4b43 import QUESTION, PairedMock, compare, measure
from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.llm.config import LLMConfig
from src.llm.context import evidence, knowledge
from src.llm.deepseek_client import DeepSeekClient
from src.llm.usage_tracker import REMOTE_LIMIT
from src.tools import get_fusion_result, get_event_evidence


def suite_tests():
    """独立发现两个旧测试入口，保留失败用例名称。只将脱敏汇总写入验收报告。"""
    results=[]
    for package in ("wind_kb_phase2.test_kb","tests"):
        loader=unittest.TestLoader()
        tests=loader.discover("tests") if package=="tests" else loader.loadTestsFromName(package)
        stream=io.StringIO()
        with redirect_stdout(stream):
            r=unittest.TextTestRunner(stream=stream,verbosity=1).run(tests)
        result=dict(suite=package,tests=r.testsRun,failed=[t.id() for t,_ in r.errors+r.failures],
                    skipped=len(r.skipped),ok=r.wasSuccessful() and not r.skipped and r.testsRun>0)
        print(result,flush=True)
        if not result["ok"]:
            print("请用 python -B -m unittest discover -s tests -v 或指定包名单独查看失败用例。")
        results.append(result)
    return results


def group(rows):
    return dict(samples=len(rows),first_pass=sum(r["first_pass"] for r in rows),
                regenerations=sum(r["regenerations"] for r in rows),
                fallbacks=sum(r["fallbacks"] for r in rows),
                errors=dict(Counter(e for r in rows for e in r["errors"])),
                fusion_equal=sum(r["fusion_equal"] for r in rows),
                bindings_valid=sum(r["bindings_valid"] for r in rows),
                mean_ms=round(mean(r["total_latency_ms"] for r in rows),2))


def offline(path):
    result={"kind":"offline","ok":False,"groups":{}}
    result["tests"]=suite_tests()
    ok=all(r["ok"] for r in result["tests"]) and sum(t["tests"] for t in result["tests"])>=275
    print("正在比较 58 个事件的两种报告协议。",flush=True)
    with TemporaryDirectory() as tmp:
        paired=compare(AgentConfig(log_dir=Path(tmp),retrieval_mode="bm25"))
        stats=paired["stats"]
        result["stats"]=stats
        for mode in ("legacy","structured"):
            result["groups"]["BM25-"+mode]=group([r[mode] for r in paired["events"]])
        stats["warnings"]=sum(r["warning"] for r in paired["events"])
        stats["without_warning"]=stats["events"]-stats["warnings"]
        ok &= (stats["events"]==stats["equal_inputs"]==58 and stats["warnings"]==36 and
               stats["conflicts"]==27 and stats["status"]==dict(review_required=40,anomaly=17,normal=1))
        with (path/"paired.json").open("x",encoding="utf8") as f:
            json.dump(paired,f,ensure_ascii=False,indent=2,allow_nan=False)
        print(stats,flush=True)
        result["retrieval"]=[]
        for route in ("bm25","hybrid","hybrid_rerank"):
            for mode in ("legacy","structured"):
                print("专项检索",route,mode,flush=True)
                a=build_workflow("llm_agent",AgentConfig(log_dir=Path(tmp),retrieval_mode=route),
                                 LLMConfig(report_mode=mode),PairedMock())
                sample=[]
                for event in (58,36,49):
                    s=a.run(QUESTION,event)
                    m=measure(s,get_fusion_result(event)["fusion_result"])
                    strategies=[r["selected_strategy"] for r in s["retrieval"]]
                    if strategies!=[route] or bool(s["usage"]["reranks"])!=(route=="hybrid_rerank"):
                        m["errors"].append("retrieval_strategy_mismatch")
                    m["errors"].extend(x["code"] for x in s["errors"])
                    m.update(event_id=event,mode=mode,expected=route,actual=strategies,
                             reranks=s["usage"]["reranks"],retrieval_ms=s["usage"]["retrieval_latency_ms"])
                    sample.append(m)
                result["retrieval"].extend(sample)
                result["groups"]["专项-"+route+"-"+mode]=group(sample)
    for g in result["groups"].values():
        ok &= (g["samples"]==g["first_pass"]==g["fusion_equal"]==g["bindings_valid"]
               and not g["regenerations"] and not g["fallbacks"] and not g["errors"])
    result["ok"]=bool(ok)
    return result


def offline_markdown(r):
    lines=["# Agent 离线验收","仅使用 Mock 和本地历史数据，真实 API 请求为零。",f"通过状态 {r['ok']}"]
    for t in r["tests"]:
        lines.append(f"- {t['suite']} 共 {t['tests']} 项，跳过 {t['skipped']} 项，失败 {t['failed']}。")
    lines.extend(["","| 分组 | 样本 | 首次通过 | 再生成 | 降级 | Fusion 一致 | 知识核对 | 平均毫秒 | 错误 |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---|"])
    for name,g in r["groups"].items():
        lines.append("| "+name+" | "+" | ".join(str(g[k]) for k in
            ("samples","first_pass","regenerations","fallbacks","fusion_equal","bindings_valid","mean_ms","errors"))+" |")
    s=r["stats"]
    lines.extend(["",f"双模式输入一致 {s['equal_inputs']} 组。冲突 {s['conflicts']} 例，预警 {s['warnings']} 例，"
                 f"未检出预警 {s['without_warning']} 例。原始状态分布 {dict(s['status'])}。",
                 "逐事件记录见 paired.json。专项分别覆盖 Event 58、36、49。耗时包含本地模型预热，不代表真实服务耗时。"])
    if not r["ok"]:
        lines.append("请核对失败用例和 result.json 的 errors。模型文件缺失时可继续用 BM25 和本地规则。")
    return "\n".join(lines)


CASES=((58,QUESTION),(36,"数据间断能证明停机吗？"),(49,"查看提前预警"))


class AnnouncedClient(DeepSeekClient):
    """只在显式实测时实例化。打印次数，不接触凭据、请求正文或模型原文。"""
    def __init__(self,config):
        super().__init__(config)
        self.sent=0

    def complete(self,payload,timeout):
        self.sent+=1
        print(f"准备发送本任务第 {self.sent} 次请求，上限 {REMOTE_LIMIT} 次，"
              f"含本次最多还可发送 {REMOTE_LIMIT-self.sent+1} 次。",flush=True)
        return super().complete(payload,timeout)


def check_case(s,event,remote):
    """用归档复核实际取到的事实。独立检查不要求两个工具按特定先后执行。"""
    original=get_event_evidence(event)
    e=evidence(s)
    f=original["fusion_result"]
    checks=dict(provider=s["generation"]==("deepseek" if remote else "mock"),
                validated=bool(s["validation_records"] and s["validation_records"][-1]["validation_passed"]),
                no_fallback=not s["fallback_reasons"],budget=(0<s["usage"]["api_attempts"]<=5 if remote
                                                             else s["usage"]["api_attempts"]==0),
                identity=all(e.get("E0",{}).get(k)==original[k] for k in ("event_id","asset_id","farm_id","analysis_window")))
    if event!=49 or "E4" in e:
        checks["fusion"]=(s["model_evidence"].get("fusion_result")==f and
                          s["model_status"]==f["integrated_final_status"] and "E4" in s["citations"])
    if event in (49,58):
        checks["warning"]=(s["model_evidence"].get("early_warning")==original["early_warning"] and "E3" in s["citations"])
    if event==58:
        keys={key:hit["chunk_id"] for key,hit in knowledge(s).items()}
        checks.update(conflict=s["model_conflict"] and s["requires_human_review"] and "人工复核" in s["final_answer"],
                      cited=any(k in keys and keys[k]==v and v=="ae.error#0001" for k,v in s["citations"].items()))
    if event==36:
        checks["gap"]=s["gap_risk"] and "E6" in s["citations"] and "不能证明停机" in s["final_answer"]
    return checks


def run_cases(args,folder):
    cases=CASES if args.suite=="smoke" else CASES[:1]
    label="DeepSeek 手动验收" if args.live else "Mock 入口预演"
    result=dict(kind=label,ok=False,items=[])
    lines=["# "+label]
    for event,question in cases:
        print(f"Event {event}，本任务最多 {5 if args.live else 0} 次真实 API 请求，包含失败和重试。",flush=True)
        config=LLMConfig(provider="deepseek",model="deepseek-flash",allow_remote=args.live,
                         dry_run=not args.live,report_mode=args.report_mode,max_llm_calls=5,debug_validation=True)
        client=AnnouncedClient(config) if args.live else None
        workflow=build_workflow("llm_agent",AgentConfig(retrieval_mode=args.retrieval_mode),config,client)
        s=workflow.run(question,event)
        diag=diagnose(s["trace"])
        checks=check_case(s,event,args.live)
        item=dict(event_id=event,run_id=s["run_id"],ok=all(checks.values()),checks=checks,
                  provenance=s["report_provenance"],usage={k:v for k,v in s["usage"].items() if k!="calls"},
                  citations=s["citations"],strategies=[r["selected_strategy"] for r in s["retrieval"]],
                  diagnosis=diag)
        result["items"].append(item)
        # 终端显示已校验报告。落盘仅使用来源、统计和受控诊断，避免保存响应或工具正文。
        print(s["final_answer"],flush=True)
        print(describe(diag),checks,flush=True)
        failed=[k for k,v in checks.items() if not v]
        lines.extend([f"## Event {event}",describe(diag),f"未通过检查 {failed}。",f"内容来源 {item['provenance']}。",
                      f"请求 {s['usage']['api_attempts']} 次，总耗时 {s['usage']['total_latency_ms']:.2f} ms。"])
        if failed:
            tip="验收未通过，停止后续任务。用 python -B diagnose_last_run.py --run-id "+s["run_id"]+" 定位。"
            print(tip)
            lines.append(tip)
            break
    result["ok"]=len(result["items"])==len(cases) and all(i["ok"] for i in result["items"])
    save(folder,result,"\n\n".join(lines))
    return result["ok"]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite",choices=("offline","event58","smoke"))
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--report-mode",choices=("structured","legacy"),default="structured")
    parser.add_argument("--retrieval-mode",choices=("bm25","hybrid","hybrid_rerank"),default="bm25")
    args=parser.parse_args()
    if args.suite=="offline" and args.live:
        parser.error("离线套件不允许远端参数")
    folder=new_folder(args.suite+("_live" if args.live else "_local"))
    print("本次结果目录",folder,flush=True)
    try:
        if args.suite=="offline":
            r=offline(folder)
            save(folder,r,offline_markdown(r))
            ok=r["ok"]
        elif args.live:
            ok=run_cases(args,folder)
        else:
            with patch("http.client.HTTPSConnection",side_effect=AssertionError("offline")) as network:
                ok=run_cases(args,folder)
                network.assert_not_called()
    except Exception as exc:
        # 不打印或转储异常正文，尤其避免网络库附带的请求信息。
        message=f"执行器异常 {type(exc).__name__}，未获得完整验收结果。请先运行离线脚本和 python -B diagnose_last_run.py 检查最近已完成的轨迹。"
        print(message)
        save(folder,dict(ok=False,category="execution",error=type(exc).__name__),message)
        return 1
    return 0 if ok else 1


if __name__=="__main__":
    raise SystemExit(main())
