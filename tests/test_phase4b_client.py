"""只使用本地替身模拟 HTTP 和用量字段，测试不会访问外网。"""
import json
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch,MagicMock

from src.llm.base import LLMError,payload,decode
from src.llm.config import LLMConfig
from src.llm.deepseek_client import DeepSeekClient
from src.llm.mock_client import MockClient,response
from src.llm.usage_tracker import UsageTracker,NA,usage_fields


class ClientTests(TestCase):
    def setUp(self):
        self.cfg=LLMConfig(provider="deepseek",allow_remote=True,model="deepseek-flash")
        self.tracker=UsageTracker(self.cfg,"fixture",perf_counter())
        self.body=payload(self.cfg,[{"role":"user","content":"JSON"}])
        # 即便用户本机设置了真实密钥，测试也只会使用隔离环境中的虚拟值。
        env=patch.dict("os.environ",{"DEEPSEEK_API_KEY":"fixture-secret"})
        env.start()
        self.addCleanup(env.stop)
        network=patch("http.client.HTTPSConnection")
        self.connection=network.start()
        self.addCleanup(network.stop)

    def fake(self,status=200,raw=None):
        reply=MagicMock()
        reply.status=status
        reply.read.return_value=raw if raw is not None else json.dumps(response({"result":"ok"})).encode()
        return reply

    def test_explicit_permission(self):
        for cfg in (LLMConfig(provider="deepseek"),LLMConfig(provider="deepseek",allow_remote=True,dry_run=True)):
            with self.assertRaisesRegex(LLMError,"remote_disabled"):
                DeepSeekClient(cfg).complete({},1)
        with patch.dict("os.environ",{"DEEPSEEK_API_KEY":""}):
            with self.assertRaisesRegex(LLMError,"missing_api_key"):
                DeepSeekClient(self.cfg).complete({},1)
        self.connection.assert_not_called()

    def test_host_and_payload(self):
        with self.assertRaises(ValueError):
            LLMConfig(base_url="https://invalid.example")
        with self.assertRaisesRegex(LLMError,"sensitive_payload"):
            DeepSeekClient(self.cfg).complete({"user":"fixture-secret"},1)
        self.connection.assert_not_called()

    def test_http_and_usage(self):
        obj=response({"ok":True})
        obj["usage"]=dict(prompt_tokens=80,completion_tokens=25,total_tokens=105,prompt_cache_hit_tokens=17)
        self.connection.return_value.getresponse.return_value=self.fake(raw=json.dumps(obj).encode())
        self.tracker.invoke(DeepSeekClient(self.cfg),self.body,"report")
        method,path=self.connection.return_value.request.call_args.args
        self.assertEqual((method,path),("POST","/chat/completions"))
        body=json.loads(self.connection.return_value.request.call_args.kwargs["body"])
        self.assertEqual(body["model"],"deepseek-flash")
        self.assertEqual(body["thinking"],{"type":"disabled"})
        self.assertEqual(body["response_format"]["type"],"json_object")
        self.assertEqual(self.tracker.summary()["total_tokens"],105)
        self.assertEqual(self.tracker.summary()["cached_tokens"],17)
        self.assertNotIn("fixture-secret",json.dumps(self.tracker.summary()))
        self.assertEqual(usage_fields({"prompt_tokens_details":{"cached_tokens":9}})["cached_tokens"],9)

    def test_429_retry_count(self):
        self.connection.return_value.getresponse.side_effect=[self.fake(429),self.fake()]
        self.tracker.invoke(DeepSeekClient(self.cfg),self.body,"plan")
        self.assertEqual(self.tracker.summary()["llm_calls"],2)
        self.assertEqual(self.tracker.retries,1)
        self.assertEqual(self.tracker.calls[0]["error_code"],"http_429")
        self.assertEqual(self.tracker.summary()["total_tokens"],NA)

    def test_timeout_and_5xx(self):
        self.connection.return_value.getresponse.side_effect=[TimeoutError(),self.fake(503)]
        with self.assertRaisesRegex(LLMError,"http_503"):
            self.tracker.invoke(DeepSeekClient(self.cfg),self.body,"plan")
        self.assertEqual(self.connection.return_value.request.call_count,2)
        self.assertEqual(self.tracker.calls[0]["error_code"],"timeout")

    def test_no_retry_auth_or_redirect(self):
        for status in (401,403,302):
            self.connection.return_value.getresponse.return_value=self.fake(status)
            with self.assertRaises(LLMError):
                self.tracker.invoke(DeepSeekClient(self.cfg),self.body,"plan")
        self.assertEqual(self.tracker.retries,0)

    def test_malformed_response(self):
        for bad in (b"{}",b"not-json",b'{"choices":[]}'):
            self.connection.return_value.getresponse.return_value=self.fake(raw=bad)
            with self.assertRaisesRegex(LLMError,"invalid_response"):
                self.tracker.invoke(DeepSeekClient(self.cfg),self.body,"plan")
        with self.assertRaises(ValueError):
            decode('{"a":1,"a":2}')

    def test_retry_still_obeys_budget(self):
        tracker=UsageTracker(LLMConfig(max_llm_calls=1),"fixture",perf_counter())
        with self.assertRaisesRegex(LLMError,"llm_budget"):
            tracker.invoke(MockClient([TimeoutError()]),self.body,"plan")
        self.assertEqual(len(tracker.calls),1)
        self.assertEqual(tracker.retries,0)

    def test_token_guards(self):
        for cfg in (LLMConfig(max_input_tokens=1),LLMConfig(max_total_tokens=2),LLMConfig(max_output_tokens=0)):
            tracker=UsageTracker(cfg,"fixture",perf_counter())
            with self.assertRaisesRegex(LLMError,"token_budget"):
                tracker.invoke(MockClient(),self.body,"plan")
            self.assertFalse(tracker.calls)
        tracker=UsageTracker(LLMConfig(max_execution_time=1),"fixture",perf_counter()-3)
        with self.assertRaisesRegex(LLMError,"time_budget"):
            tracker.invoke(MockClient(),self.body,"plan")

    def test_mock_never_counts_tokens(self):
        fake=response({"ok":True})
        fake["usage"]={"prompt_tokens":70,"completion_tokens":8,"total_tokens":78}
        self.tracker.invoke(MockClient([fake]),self.body,"plan")
        self.assertEqual(self.tracker.summary()["total_tokens"],NA)
