"""预算是每轮独立的。末尾预留报告和终止两个节点。"""
from dataclasses import dataclass
from pathlib import Path
from ..paths import PROJECT
from .governance import Limits


@dataclass(frozen=True)
class AgentConfig:
    max_tool_calls: int = 8
    max_supplements: int = 2
    max_steps: int = 56
    # 本地只读嵌入场景可显式禁用持久化，原 CLI 仍按默认位置记录脱敏轨迹。
    log_dir: Path | None = PROJECT / ".agent_logs"
    allow_rerank: bool = True
    # 仅供同题检索对照。空值表示保持模型选择的模式和原有动态路由。
    retrieval_mode: str | None = None
    reuse_aggregate: bool = True
    limits: Limits = Limits()

    def __post_init__(self):
        if self.retrieval_mode not in (None,"bm25","hybrid","hybrid_rerank"):
            raise ValueError("未知的检索对照模式")
        if self.retrieval_mode=="hybrid_rerank" and not self.allow_rerank:
            raise ValueError("当前配置禁止重排序")
        if any(type(n) is not int or n < 0 for n in
               (self.max_tool_calls, self.max_supplements, self.max_steps)) or self.max_steps < 3:
            raise ValueError("预算必须是非负整数，图至少需要三步")
