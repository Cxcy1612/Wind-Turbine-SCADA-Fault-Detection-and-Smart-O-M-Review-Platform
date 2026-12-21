"""模型与预算。密钥不进入配置对象、LangGraph 状态或命令行。"""
from dataclasses import dataclass, field
import math
import os
import re


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "mock"
    model: str = field(default_factory=lambda: os.getenv("DEEPSEEK_MODEL","deepseek-flash"))
    base_url: str = field(default_factory=lambda: os.getenv("DEEPSEEK_BASE_URL","https://api.deepseek.com"))
    allow_remote: bool = False
    dry_run: bool = False
    temperature: float = 0.1
    max_llm_calls: int = 5
    max_input_tokens: int = 80000
    max_output_tokens: int = 5000
    max_total_tokens: int = 85000
    per_request_tokens: int = 1000
    request_timeout: float = 30.
    max_retries: int = 1
    max_execution_time: float = 120.
    max_no_progress: int = 2
    debug_validation: bool = False
    debug_decision: bool = False
    report_mode: str = "legacy"

    def __post_init__(self):
        if self.report_mode not in {"legacy","structured"}:
            raise ValueError("报告模式仅支持 legacy 或 structured")
        if self.provider not in {"mock","deepseek"}:
            raise ValueError("未知模型提供商")
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}",self.model)
                or self.model.lower().startswith("sk-") or self.model==os.getenv("DEEPSEEK_API_KEY")):
            raise ValueError("模型标识不合法")
        if self.base_url.rstrip("/") not in {"https://api.deepseek.com","https://api.deepseek.com/v1"}:
            raise ValueError("DeepSeek 客户端仅允许官方 HTTPS 地址")
        if not 0 <= self.temperature <= 2:
            raise ValueError("temperature 超出范围")
        for value in (self.max_llm_calls,self.max_input_tokens,self.max_output_tokens,
                      self.max_total_tokens,self.max_retries,self.per_request_tokens,self.max_no_progress):
            if type(value) is not int or value < 0:
                raise ValueError("预算必须是非负整数")
        if self.max_no_progress < 1 or any(not math.isfinite(t) or t<=0
                for t in (self.max_execution_time,self.request_timeout)):
            raise ValueError("时间和无进展上限必须为正")
