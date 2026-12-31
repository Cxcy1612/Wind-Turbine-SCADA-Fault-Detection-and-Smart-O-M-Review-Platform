"""只写操作摘要。查询正文和会话标识不直接落盘。"""
import hashlib
import json
import re
from pathlib import Path


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def safe_args(args: dict) -> dict:
    safe = {}
    for key in ("event_id","sensor","top_k","mode"):
        if key in args:
            safe[key] = args[key]
    if "query" in args:
        safe["query_hash"] = digest(args["query"])
    return safe


def record(state, name, ms, tool):
    """每个实际节点一条记录，工具执行次数不重复计入后续更新节点。"""
    return dict(session_id=digest(state["session_id"]),run_id=state["run_id"],
                trace_id=state["run_id"],task_id=state["run_id"],
                tool_execution={k:tool[k] for k in ("status","tool_call_id","fingerprint","started_at","queue_ms",
                    "retries","attempts","total_ms","new_evidence","remaining","release_ms","error_type","stop_reason","first_failure") if k in tool},
                node_name=name,step_number=state["current_step"],tool_name=tool.get("tool_name"),
                tool_arguments=tool.get("arguments",{}),tool_result_summary=tool.get("summary"),
                execution_time_ms=ms,cache_hit=tool.get("cache_hit",False),
                intent=state["intent"],routing_reason=state["routing_reason"],
                evidence_status=state["evidence_status"],error_code=tool.get("error_code"),
                stop_reason=state["stop_reason"],stats=state["stats"] if name=="finalize" else None)


def write_trace(folder: Path, run: str, records: list[dict]) -> None:
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/f"{run}.jsonl").open("x",encoding="utf8") as f:
        for item in records:
            f.write(json.dumps(item,ensure_ascii=False,allow_nan=False)+"\n")


def read_trace(folder: Path, run: str) -> list:
    if not re.fullmatch(r"[a-f0-9]{32}",run):
        raise ValueError("无效 run_id")
    return [json.loads(row) for row in (folder/f"{run}.jsonl").read_text(encoding="utf8").splitlines()]
