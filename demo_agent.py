"""本地历史事件复核入口。交互模式在同一进程内复用工作流、模型及向量缓存。"""
import argparse
import json
import os
from uuid import uuid4

from src.agent.config import AgentConfig
from src.agent.tracing import read_trace


def show(s, args):
    if args.json:
        print(json.dumps(s,ensure_ascii=False,allow_nan=False,indent=None if args.interactive else 2))
        return
    if s.get("provider"):
        print("执行模式",s["mode"],"客户端",s["provider"],"报告生成",s["generation"])
        print("报告协议",s["report_mode"],"内容来源",s["report_provenance"])
    if s.get("fallback_reasons"):
        print("已降级到本地规则",s["fallback_reasons"])
    if args.debug_decision:
        print("取证决策与本地脱敏预览",json.dumps(s.get("decision_debug",[]),ensure_ascii=False,indent=2))
        print("检索路由摘要",json.dumps([h["summary"] for h in s["tool_history"]
                                       if "route_debug" in h.get("summary",{})],ensure_ascii=False,indent=2))
    for item in s.get("validation_records",[]):
        if not item["validation_passed"]:
            print("校验拒绝",item["llm_call_index"],item["validation_stage"],
                  [(v["field"],v["code"],v["rule"]) for v in item["validation_errors"]])
    if args.debug_validation:
        print("本次报告校验记录",json.dumps(s.get("validation_records",[]),ensure_ascii=False,indent=2))
        print("本地脱敏预览",json.dumps(s.get("validation_debug",[]),ensure_ascii=False,indent=2))
    print(s["final_answer"])
    print(f"执行状态　{s['execution_status']}　证据　{s['evidence_status']}　停止原因　{s['stop_reason']}")
    print(f"运行编号　{s['run_id']}　耗时 {s['latency_ms']:.2f} ms")
    if args.show_plan:
        print("任务规划",s["intent"])
        if s.get("llm_plan_data"):
            print(json.dumps(s["llm_plan_data"],ensure_ascii=False,indent=2))
        for task in s["task_plan"]:
            print("  ",task["tool"],task["reason"])
    if args.show_tools:
        print("工具摘要",json.dumps(s["tool_history"],ensure_ascii=False,indent=2))
        print("调用统计",s["stats"])
    if args.show_trace:
        for record in s["trace"]:
            print(json.dumps(record,ensure_ascii=False))
    if args.show_usage:
        print("用量",json.dumps(s.get("usage",{"llm_calls":0,"total_tokens":"unavailable"}),
                              ensure_ascii=False,indent=2))
    if s.get("dry_run"):
        print("离线请求预览",json.dumps(s["dry_run"],ensure_ascii=False,indent=2))


def main():
    parser = argparse.ArgumentParser(description="仅供本地历史事件复核")
    parser.add_argument("--event-id",type=int)
    parser.add_argument("--query")
    parser.add_argument("--session-id",default=uuid4().hex)
    parser.add_argument("--run-id",help="读取已保存的 JSONL 轨迹")
    parser.add_argument("--mode",choices=("rule","llm_report","llm_agent"),default="rule")
    parser.add_argument("--provider",choices=("mock","deepseek"),default="mock")
    parser.add_argument("--model",default=os.getenv("DEEPSEEK_MODEL","deepseek-flash"))
    parser.add_argument("--report-mode",choices=("legacy","structured"),default="legacy",
                        help="legacy 校验原四字段报告，structured 仅选择本轮合法编号，由本地渲染")
    parser.add_argument("--independent-tools",action="store_true",help="禁用聚合结果对同源子工具的复用")
    parser.add_argument("--debug-validation",action="store_true",help="本地查看报告脱敏预览，仅将规则和脱敏定位信息写入轨迹")
    parser.add_argument("--debug-decision",action="store_true",help="在本地查看脱敏后的决策类型、错误、路由和预算")
    parser.add_argument("--retrieval-mode",choices=("bm25","hybrid","hybrid_rerank"),
                        help="仅覆盖通用知识检索策略进行对照，默认保留 Agent 自动选择")
    for option in ("interactive","show-plan","show-tools","show-trace","json","show-usage","allow-remote","dry-run"):
        parser.add_argument("--"+option,action="store_true")
    args = parser.parse_args()
    if args.run_id:
        try:
            print(json.dumps(read_trace(AgentConfig().log_dir,args.run_id),ensure_ascii=False,indent=2))
            return
        except (ValueError,OSError):
            parser.error("未找到指定运行记录")
    if not args.interactive and not args.query:
        parser.error("请提供 --query 或使用 --interactive")
    if args.dry_run and args.mode=="rule":
        parser.error("--dry-run 请配合 --mode llm_agent 或 --mode llm_report")
    if args.mode=="rule":
        from src.agent.graph import Workflow
        workflow=Workflow(AgentConfig(retrieval_mode=args.retrieval_mode,reuse_aggregate=not args.independent_tools))
    else:
        from src.agent.llm_graph import build_workflow
        from src.llm.config import LLMConfig
        try:
            workflow=build_workflow(args.mode,config=AgentConfig(retrieval_mode=args.retrieval_mode,
                                    reuse_aggregate=not args.independent_tools),
                                    llm=LLMConfig(provider=args.provider,model=args.model,
                                    allow_remote=args.allow_remote,dry_run=args.dry_run,
                                    report_mode=args.report_mode,debug_validation=args.debug_validation,
                                    debug_decision=args.debug_decision))
        except ValueError as exc:
            parser.error(str(exc))
    query,event = args.query,args.event_id
    while True:
        if query is None:
            try:
                query = input("" if args.json else "复核问题（输入 exit 退出）> ")
            except EOFError:
                break
        if args.interactive and query.strip().lower() in {"exit","quit","退出"}:
            break
        try:
            show(workflow.run(query,event,args.session_id),args)
        except ValueError as exc:
            parser.error(str(exc))
        if not args.interactive:
            break
        query,event = None,None


if __name__=="__main__":
    main()
