"""仅支持明确授权的官方 HTTPS 非流式接口。一次 complete 只有一次网络请求。"""
import http.client
from time import perf_counter
import os
from .base import LLMError, encode, decode
from .config import LLMConfig


class DeepSeekClient:
    provider = "deepseek"

    def __init__(self, config: LLMConfig):
        self.config = config

    def preflight(self) -> None:
        cfg = self.config
        if not cfg.allow_remote or cfg.dry_run or cfg.provider!="deepseek":
            raise LLMError("remote_disabled")
        if not os.getenv("DEEPSEEK_API_KEY","").strip():
            raise LLMError("missing_api_key")

    def complete(self, payload: dict, timeout: float) -> dict:
        self.preflight()
        cfg = self.config
        key = os.environ["DEEPSEEK_API_KEY"].strip()
        if key in encode(payload):
            raise LLMError("sensitive_payload")
        end=perf_counter()+timeout
        conn = http.client.HTTPSConnection("api.deepseek.com",timeout=timeout)
        def remaining():
            left=end-perf_counter()
            if left<=0:raise TimeoutError
            if conn.sock is not None:conn.sock.settimeout(left)
        path = ("/v1" if cfg.base_url.rstrip("/").endswith("/v1") else "")+"/chat/completions"
        try:
            conn.request("POST",path,body=encode(payload).encode("utf-8"),
                         headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"})
            remaining()
            response = conn.getresponse()
            if response.status!=200:
                # 不转发响应正文，不跟随重定向，不由 HTTP 层重试。
                raise LLMError(f"http_{response.status}",response.status==429 or response.status>=500)
            remaining()
            raw = response.read(2_000_001)
            if perf_counter()>=end:raise TimeoutError
            if len(raw)>2_000_000:
                raise LLMError("invalid_response")
            return decode(raw.decode("utf8"))
        except TimeoutError:
            raise LLMError("timeout",True) from None
        except (OSError,http.client.HTTPException):
            raise LLMError("transport",True) from None
        except (ValueError,TypeError,RecursionError):
            raise LLMError("invalid_response") from None
        finally:
            conn.close()
