"""只发受限意图枚举。工具选择必须通过本地计划一致性检查。默认绝无远程请求。"""
import os,json,time,http.client
from ..llm.base import LLMError,decode,encode

def stream_decision(client,payload,timeout):
    client.preflight()
    start=time.monotonic()
    con=http.client.HTTPSConnection("api.deepseek.com",timeout=timeout)
    try:
        con.request("POST","/chat/completions",encode(payload).encode(),
          {"Authorization":"Bearer "+os.environ["DEEPSEEK_API_KEY"].strip(),"Content-Type":"application/json"})
        response=con.getresponse()
        if response.status!=200:raise LLMError("http_error",response.status==429 or response.status>=500)
        size=0
        while True:
            left=timeout-(time.monotonic()-start)
            if left<=0:raise TimeoutError()
            if con.sock:con.sock.settimeout(left)
            line=response.readline(65537)
            if not line:raise LLMError("incomplete")
            size+=len(line)
            if size>500000:raise LLMError("oversize")
            if not line.startswith(b"data:"):continue
            data=line[5:].strip()
            if data==b"[DONE]":break
            yield decode(data.decode("utf8"))
    finally:con.close()


def parse(events,allowed):
    name,args,usage="","",None
    stop=False
    for event in events:
        usage=event.get("usage") or usage
        for item in event.get("choices",[]):
            if item.get("finish_reason")=="tool_calls":stop=True
            for call in item["delta"].get("tool_calls") or []:
                if call["index"]!=0:raise ValueError()
                f=call["function"]
                name+=f.get("name") or ""
                args+=f.get("arguments") or ""
    data=decode(args)
    if not stop or name!="select_tools" or data!={"tools":allowed}:raise ValueError()
    return data["tools"],usage


def advise(plan):
    provider=plan["provider"]
    tools=plan["tools"]
    info=dict(requested=provider,used="rule",attempts=0,retries=0,tokens=None,cost=None,model=None)
    p=dict(plan,model=info)
    if provider=="rule" or not tools:return p
    if provider=="mock":
        stream=[dict(choices=[dict(delta=dict(tool_calls=[dict(index=0,function=dict(
            name="select_tools",arguments=encode(dict(tools=tools))))]),finish_reason="tool_calls")])]
        p["tools"],_=parse(stream,tools)
        info["used"]="mock"
        return p
    if os.getenv("SCADA_ALLOW_PAID")!="yes":
        info["error"]="disabled"
        return p
    from ..llm.config import LLMConfig
    from ..llm.deepseek_client import DeepSeekClient
    client=DeepSeekClient(LLMConfig(provider="deepseek",allow_remote=True))
    info["model"]=client.config.model
    payload=dict(model=client.config.model,messages=[dict(role="user",content="按给定顺序通过 select_tools 确认工具 "+encode(tools))],
        tools=[dict(type="function",function=dict(name="select_tools",parameters=dict(type="object",
           properties=dict(tools=dict(type="array",items=dict(type="string",enum=tools))),
           required=["tools"],additionalProperties=False)))],stream=True,stream_options=dict(include_usage=True),max_tokens=400)
    for i in range(2):
        try:
            client.preflight()
            info.update(attempts=i+1,retries=i)
            p["tools"],usage=parse(stream_decision(client,payload,15),tools)
            info.update(used="deepseek",tokens=usage if not i else None,error=None)
            # 计价只使用管理员提供的每百万 token 单价，未知计价留空。
            if usage and not i and all(os.getenv("SCADA_"+k) for k in ("HIT","MISS","OUT")):
                info["cost"]=sum(float(os.environ["SCADA_"+key])*usage[token] for key,token in
                  (("HIT","prompt_cache_hit_tokens"),("MISS","prompt_cache_miss_tokens"),("OUT","completion_tokens")))/1e6
            break
        except Exception as exc:
            info["error"]=type(exc).__name__
            if not (isinstance(exc,OSError) or getattr(exc,"retryable",False)):break
    return p


if __name__=="__main__":
    from .orchestrator import plan
    print(advise(plan("综合分析",provider="deepseek"))["model"])
