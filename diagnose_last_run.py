"""离线诊断 LangGraph 脱敏轨迹。仅需标准库，不读取模型配置、请求或密钥。"""
import argparse
import json
import re
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parent
LOGS=ROOT/".agent_logs"
REPORTS=ROOT/"reports"/"agent_acceptance"


def new_folder(label):
    path=REPORTS/(datetime.now().strftime("%Y%m%d_%H%M%S_%f")+"_"+label)
    path.mkdir(parents=True)
    return path


def save(path,data,markdown):
    with (path/"result.json").open("x",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
    with (path/"RESULTS.md").open("x",encoding="utf8") as f:
        f.write(markdown+"\n")
    print("验收报告",path/"RESULTS.md",flush=True)


def safe(value):
    # 不透传未知消息、模型片段、环境变量、查询或原始异常。
    if isinstance(value,str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,64}",value):
        return value
    return None


def classify(code,kind):
    if code in {"catalog_mismatch","catalog_unavailable"}:
        return "工具或证据","请核对知识文件、字典和审核清单。该轮知识已隔离，仍可使用事件检测工具。"
    if code in {"timeout","transport","http_429","time_budget"} or code.startswith("http_5"):
        return "网络或服务","检查网络和服务状态。先执行离线验证，再决定是否单次重试。"
    if code in {"missing_api_key","http_401","http_403","http_402","remote_disabled"}:
        return "授权或额度","在本地检查服务权限和账户余额，勿分享密钥。不要连续重试。"
    if code in {"llm_budget","token_budget","step_budget","tool_budget","no_progress","supplement_budget"}:
        return "预算或进展","查看请求阶段、工具重复和超时次数，保持五次请求上限。"
    if kind=="validation":
        return "校验器","核对本轮 E、KC 和关系的依赖及必填项。旧版知识声明无原文时不能反推真实措辞。"
    if kind=="tool" or code in {"tool_error","event_not_found","incomplete_evidence"}:
        return "工具或证据","检查事件编号、数据目录、审核来源和检索模型缓存，先用 Mock 复核。"
    return "模型或协议","检查阶段、JSON 字段、决策动作和剩余预算。保留安全降级。"


def diagnose(rows):
    last=rows[-1]
    origin=last.get("report_provenance",{})
    errors=[]
    def record(r,code,kind,**details):
        code=safe(code) or "unknown"
        category,tip=classify(code,kind)
        errors.append(dict(node=safe(r.get("node_name")),step=r.get("step_number"),category=category,
                           code=code,tip=tip,**details))
    for row in rows:
        for call in row.get("llm_calls",[]):
            if call.get("error_code"):
                record(row,call["error_code"],"request",stage=safe(call.get("stage")),call=call.get("llm_call_index"))
        if row.get("error_code"):
            record(row,row["error_code"],"tool",tool=safe(row.get("tool_name")))
        decision=row.get("decision",{})
        if decision.get("error_code"):
            record(row,decision["error_code"],"decision",rule=safe(decision.get("rule")))
        validation=row.get("validation",{})
        for issue in validation.get("validation_errors",[]):
            err=issue.get("rule") if issue.get("rule") in {"catalog_mismatch","catalog_unavailable"} else issue.get("code")
            record(row,err,"validation",stage=safe(validation.get("validation_stage")),
                   call=validation.get("llm_call_index"),field=safe(issue.get("field")),rule=safe(issue.get("rule")),
                   claim_index=issue.get("claim_index"),position=validation.get("diagnostics",{}).get("rejected_position"))
    reasons=last.get("fallbacks",[])
    reason=safe(reasons[-1]) if reasons else safe(origin.get("fallback_reason"))
    fallback=bool(reasons or origin.get("fallback"))
    if not fallback and last.get("stop_reason") in {"no_progress","time_budget","step_budget","tool_budget","tool_error"}:
        reason=safe(last["stop_reason"])
        fallback=True
    if reason and not errors:
        record(next((r for r in rows if reason in r.get("fallbacks",[])),last),reason,"other")
    if last.get("node_name")!="finalize":
        record(last,"incomplete_trace","other")
    checks=[r["validation"]["validation_passed"] for r in rows if "validation" in r]
    values={k:last.get("usage",{}).get(k) for k in ("api_attempts","llm_calls","regenerations",
            "retries","total_tokens","usage_complete","timeout_count","total_latency_ms")}
    return dict(run_id=last.get("run_id"),provider=safe(last.get("provider")),report_mode=safe(last.get("report_mode")),
                generation=safe(origin.get("generation") or origin.get("decision_source")),fallback=fallback,
                fallback_reason=reason,validation_history=checks,usage=values,errors=errors)


def describe(d):
    lines=[f"运行 {d['run_id']}，提供方 {d['provider']}，模式 {d['report_mode']}，生成来源 {d['generation']}。",
           f"安全降级 {'是' if d['fallback'] else '否'}，原因 {d['fallback_reason'] or '无'}，校验历史 {d['validation_history']}。"]
    for e in d["errors"]:
        detail=" ".join(f"{k}={v}" for k,v in e.items() if v is not None and k not in ("category","tip"))
        lines.append(f"- {e['category']}　{detail}。{e['tip']}")
    if not d["errors"]:
        lines.append("未发现已记录的请求、工具或报告校验错误。仍需核实任务是否取得所需证据。")
    lines.append("远端异常时仍可使用本地规则、已归档的模型结果和 Mock。工具异常时先核查相应来源。")
    lines.append("可执行 powershell -NoProfile -ExecutionPolicy Bypass -File .\\run_offline_validation.ps1 复查。")
    return "\n\n".join(lines)


def load_trace(run_id=None,live=False):
    if run_id and not re.fullmatch("[0-9a-f]{32}",run_id):
        raise ValueError("运行编号格式无效")
    paths=[LOGS/(run_id+".jsonl")] if run_id else sorted(
        (p for p in LOGS.glob("*.jsonl") if re.fullmatch("[0-9a-f]{32}",p.stem)),
        key=lambda p:p.stat().st_mtime_ns,reverse=True)
    for path in paths:
        rows=[json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
        if not rows or any(r["run_id"]!=path.stem for r in rows):
            raise ValueError("轨迹不完整")
        if not live or rows[-1].get("provider")=="deepseek":
            return rows
    raise FileNotFoundError


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id")
    parser.add_argument("--live",action="store_true",help="只读最近一次 DeepSeek 轨迹，绝不联网")
    args=parser.parse_args()
    try:
        result=diagnose(load_trace(args.run_id,args.live))
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        raise SystemExit("找不到匹配轨迹或轨迹损坏。请核对 .agent_logs 和 32 位 run_id，可先运行 Mock 生成轨迹。")
    text=describe(result)
    print(text)
    save(new_folder("diagnosis"),result,"# Agent 运行诊断\n\n"+text)
