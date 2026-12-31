"""从 SQLite 事件、浏览器消费记录、HTTP 正文计数和进程采样生成可复核的逐轮对照。"""
from math import ceil
from statistics import median

from .m23_verify import read, save, M1, M22


def metrics(sample,job,resources):
    events=job["events"]
    changes=sample["changes"]
    frames=sample["frames"]
    seq=[item[0] for item in events]
    assert changes[-1]["n"]==job["files"] and job["hits"]==0
    assert all(y["n"]>=x["n"] and y["seq"]>x["seq"] for x,y in zip(changes,changes[1:]))
    # Vue 可以合并多个 DOM 更新。对每个已完成文件取最先包含它的可见计数。
    shown=[next(c["at"] for c in changes if c["n"]>=n)-t
           for _,action,t,n in events if action=="completed_file"]
    data=[s for s in resources if sample["start"]<=s[0]<=sample["end"]]
    assert len(data)>2
    cpu=data[-1][1]-data[0][1]
    online=sample["online"]
    sse=sample["type"]=="sse"
    if sse:
        assert frames==seq, "客户端消费序号与 SQLite 持久序号不一致"
    reconnect=None
    if online:
        count=max(c["n"] for c in changes if c["at"]<online)
        reconnect=next(c["at"] for c in changes if c["at"]>=online and c["n"]>count)-online
    values=dict(http=sample["requests"],streams=sample["connections"],sent=sample["pushes"],
        received=len(frames),body_bytes=sample["upload"]+sample["download"],
        p50_ms=median(shown),p95_ms=sorted(shown)[ceil(len(shown)*.95)-1],
        first_ms=next(c["at"] for c in changes if c["n"])-sample["start"],reconnect_ms=reconnect,
        missing=len(set(seq)-set(frames)) if sse else None,duplicates=len(frames)-len(set(frames)) if sse else None,
        cpu_pct=cpu*100000/(data[-1][0]-data[0][0]),rss_mib=max(x[2] for x in data),
        task_s=job["elapsed_ms"]/1000,end_to_end_s=(sample["end"]-sample["start"])/1000)
    return values


def report(out):
    tasks=read(out/"performance-tasks.json")
    resources=read(out/"backend-samples.json")
    samples=[read(out/(method+"-"+str(n)+".json")) for n in range(1,7) for method in ("poll","sse")]
    workers={s["workers"] for s in samples}
    assert len(workers)==1 and len(tasks)==12
    data={s["task"]:metrics(s,tasks[s["task"]],resources) for s in samples}
    summary={}
    text=["# M2.3 实测 · 轮询与 SSE", "",
          f"独立 SQLite、Edge 生产包，每组 3 轮，按轮次交换顺序。每轮 {len(read(out/'performance-values.json'))} 份 B、C 文件、{next(iter(workers))} 个计算进程，业务结果命中均为 0。另用独立线程与身份预热一次进程池，沿用 M1 投影，未清空系统文件缓存。",
          "", "所有轮次逐文件核对数据版本、可比样本数和出力差距，均与两份存档完全一致。",
          f"- M1 存档 [{M1}](../{M1})",f"- M2.2 存档 [{M22}](../{M22})",
          "", "两种方式均在同一后端记录业务事件。轮询按旧版约 850 ms 的间隔读取列表、详情和已完成结果。SSE 订阅所选任务，终态再读详情与结果。传输量差异也包含途中读取结果的差异。"]
    def table(values):
        return " | ".join("—" if x is None else f"{x:.2f}" if isinstance(x,float) else str(x) for x in values)
    for offline in (False,True):
        text.extend(["","## "+("中途离线约 1.25 秒" if offline else "持续联网"),"",
            "| 模式 | 轮 | HTTP | SSE | 发送 | 接收 | 正文字节 | 显示 P50 ms | P95 ms | 首进度 ms | 恢复 ms | 漏 | 重 | CPU % | RSS MiB | 任务 s | 端到端 s |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for method in ("poll","sse"):
            rows=[]
            for s in samples:
                if s["type"]!=method or bool(s["online"])!=offline:
                    continue
                values=data[s["task"]]
                rows.append(values)
                text.append(f"| {method} | [{s['index']}]({method}-{s['index']}.json) | "+table(values.values())+" |")
            assert len(rows)==3
            med={k:median(r[k] for r in rows) if rows[0][k] is not None else None for k in rows[0]}
            summary[method+("-reconnect" if offline else "-online")]=med
            text.append(f"| **{method}** | **中位数** | "+table(med.values())+" |")
    text.extend(["","## 计量范围","",
        "- HTTP 是测试服务实际收到的 /api/jobs 系列请求数，含建流、提交和结果。上行与下行正文由 ASGI 逐块计字节，含 SSE 帧，不含 HTTP 头、TCP、静态资源和测试探针。中断时已交给服务器发送的字节不保证抵达客户端。",
        "- 发送是成功交给 ASGI 的带编号事件数。接收按浏览器实际读取的流解析，逐条与持久序号对照，独立于 Vue 合并更新。快照轮询没有事件流，漏重列不适用。全部任务终态均核对文件总数。",
        "- 显示延迟从事务内文件完成事件时间戳到首次包含该文件的 DOM 变更，用同机时钟。首进度从提交请求到非零完成计数。恢复从请求浏览器恢复网络到首次可见计数前进。常连组没有断网，故留空。",
        "- CPU 为服务与计算子进程 CPU 时间差除以实测时间，100% 代表一核。RSS 为进程工作集相加的采样峰值，共享页可能重复计数。约每 50 ms 采样，观测区间为提交至页面结果就绪。任务耗时取库中创建至终态时间，端到端含浏览器等待结果。",
        "- 样本量有限。未做公网、代理、跨机时钟或大规模用户测试。详细记录见 [进程采样](backend-samples.json)、[数据库事件](performance-tasks.json)、[逐文件数值](performance-values.json) 和 [逐轮指标](metrics.json)。"])
    (out/"PERFORMANCE.md").write_text("\n".join(text)+"\n",encoding="utf8")
    save(out/"metrics.json",dict(medians=summary,by_task=data))
    print(summary,flush=True)
