"""兼容非流式 Chat Completions 的统一调用边界。"""
import json
from typing import Protocol


class LLMError(Exception):
    def __init__(self, code: str, retryable: bool=False):
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class LLMClient(Protocol):
    provider: str
    def complete(self, payload: dict, timeout: float) -> dict: ...


def encode(data) -> str:
    return json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":"))


def decode(text: str) -> dict:
    """拒绝重复键、非对象及非有限值，避免同一参数出现两种解释。"""
    def pairs(items):
        if len(dict(items)) != len(items):
            raise ValueError("duplicate_key")
        return dict(items)
    obj = json.loads(text,object_pairs_hook=pairs)
    if not isinstance(obj,dict):
        raise ValueError("object_required")
    encode(obj)
    return obj


def payload(config, messages, tools=None) -> dict:
    body = dict(model=config.model,messages=messages,thinking={"type":"disabled"},
                temperature=config.temperature,stream=False)
    if tools:
        body.update(tools=tools,tool_choice="auto")
    else:
        body["response_format"] = {"type":"json_object"}
    return body
