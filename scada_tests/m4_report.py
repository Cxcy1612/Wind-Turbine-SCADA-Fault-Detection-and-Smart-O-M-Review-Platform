"""所有表格均从本次 CSV 与核验记录生成。"""
from pathlib import Path
import json
import csv
from statistics import mean
from html import escape


def render(out:Path):
    def read(file):
        return list(csv.DictReader((out/(file+".csv")).open(encoding="utf-8-sig")))
    def load(file):
        return json.loads((out/(file+".json")).read_text("utf8"))
    errors=read("m3_errors")
    metrics=read("metrics")
    perf=read("performance")
    audit=read("eligibility")
    obs=load("observations")
    check=load("violations")
    q=read("queries")
    acceptance=load("acceptance")
    def table(headers,rows):
        block=["| "+" | ".join(headers.split())+" |","|"+"---|"*len(headers.split())]
        for row in rows:
            block.append("| "+" | ".join(str(v) for v in row)+" |")
        return "\n".join(block)
    def values(d,keys):
        return [f"{float(d[k]):.5f}" if d[k] else "—" for k in keys.split()]
    def gain(d):
        return f"{float(d['gain']):+.2%}" if d["gain"] else "—"
    def group(data,farm="*",regime="all"):
        return [r for r in data if r["asset"]=="*" and r["regime"]==regime and r["farm"]==farm]
    full=group(errors)
    head=group(metrics)
    diagnostic=["# M3 误差分解",
        f"原存档 20261230_160347_126675_m3 的 {check['m3_rows']:,} 条逐点记录。每台原始误差已核对原存档。下表合并不同机组时先用该文件训练段功率标准差缩放误差，再按配对点统计。M3 原报告按机组等权平均相对改善率，故两份报告的总体数值略有区别。",
        table("分钟 方法 配对 P50 P90 P95 P99 MAE RMSE 胜 平 负",[
            [x["horizon"],x["method"],x["common"],*values(x,"p50 p90 p95 p99 mae rmse"),x["wins"],x["ties"],x["losses"]] for x in full]),
        "## 为什么 MAE 和 RMSE 的方向不同",
        "下表计算 Ridge 减持久性的平方误差。按持久性绝对误差的第 95 百分位分组，各组差额均除以全组配对数。两列相加得到均方误差变化。该诊断在评分后进行，不用于选择预测起点。",
        table("分钟 基线大误差组贡献 其余贡献 MSE变化 Ridge逐点胜率",[
            [x["horizon"],*values(x,"top5_sq_delta rest_sq_delta mean_sq_delta"),f"{int(x['wins'])/int(x['common']):.2%}"] for x in full if x["method"]=="Ridge"]),
        "Ridge 的中位绝对误差较高，逐点落后次数更多。它在基线大误差组减少的平方误差超过其余样本增加的平方误差，因此总体 RMSE 下降。这里描述的是误差构成，不能推断真实设备原因。",
        "## 按历史波动分组",
        "每个起点只取截至该格的连续 36 格功率标准差，按文件训练期的第 25、75 百分位划分平稳和高波动。中间组另见 CSV。无连续历史的点不强行归组。工况只表示功率波动，不代表设备状态。",
        table("分钟 波动 方法 配对 MAE RMSE P95 MAE改善",[
             [x["horizon"],label,x["method"],x["common"],*values(x,"mae rmse p95"),gain(x)]
             for key,label in [("stable","平稳"),("volatile","高波动")] for x in group(errors,regime=key)]),
        "## 风场分布",
        table("场 分钟 方法 配对 P50 P90 P95 P99 MAE RMSE",[
           [farm,x["horizon"],x["method"],x["common"],*values(x,"p50 p90 p95 p99 mae rmse")]
           for farm in "ABC" for x in group(errors,farm)]),
        "分机组和各波动组明细见 [m3_errors.csv](m3_errors.csv)。机组行保留原数据尺度，星号表示聚合层级。"]
    def write(name,blocks):
        with (out/name).open("x",encoding="utf8") as f:
            f.write("\n\n".join(blocks)+"\n")
    write("M3误差分析.md",diagnostic)
    report=["# M4 相似历史曲线检索与时序 RAG",
        "## 同起点对比",
        f"{check['files']} 份文件从各自评估首格起每 36 格抽取一个起点，共 {len(q):,} 个，含缺测和文件尾部。{sum(int(v['returned'])>0 for v in q):,} 个起点有召回。功率单通道 6 小时，Top 5 续段各时距分别取有效实测中位数，不按结果补选。Persistence、Ridge 均逐点核对 M3 存档。四种方法和真值同时有效才计算误差。",
        "每文件使用同一个训练段功率标准差缩放误差，汇总按有效点评价。改善率为 1 − 方法 MAE / 持久性 MAE，分母为零时留空。预测覆盖率为成功生成预测的起点占全部抽样起点的比例。机组明细保留原尺度。时间轴相互独立。",
        table("分钟 方法 候选 预测覆盖 配对 配对覆盖 MAE RMSE P95 MAE改善",[
         [x["horizon"],x["method"],x["candidates"],f"{float(x['coverage']):.2%}",x["common"],f"{float(x['common_rate']):.2%}",*values(x,"mae rmse p95"),gain(x)] for x in head]),
        "## DTW 消融",
        "固定每文件首格为锚点，36 个输入格加 6 个保留格，候选步长 42 格。24 小时模式步长为 150 格。只用同文件且整段已在查询前结束的候选。窗口内标准化后取 12 段均值，结合候选池尺度归一化的均值、标准差、极值、首尾差和平均绝对变化。形态占 60%，统计距离占 40%。第一阶段最多 16 个，DTW 用窗口长度十分之一向下取整的带宽替换形态距离，统计项不变。先冻结，再读取历史后续。固定分块避免交叠和结局混入其他候选，可能漏掉跨块的相似走势。",
        table("分钟 DTW相对初排MAE改善 DTW相对初排RMSE改善 DTW相对初排P95改善 机组MAE更好数",[
         [a["horizon"],*[f"{1-float(b[k])/float(a[k]):+.2%}" for k in ["mae","rmse","p95"]],
          sum(r["asset"]!="*" and r["horizon"]==a["horizon"] and r["method"]=="DTW" and r["gain"]!="" and float(r["gain"])>0 for r in metrics)]
         for a,b in zip(head[2::4],head[3::4])]),
        "最后一列比较 DTW 与持久性。完整机组、风场和时距结果在 [metrics.csv](metrics.csv)。",
        table("方法 平均毫秒 中位毫秒 P95毫秒 最大跟踪分配字节",[
          [r["method"],*values(r,"avg_ms median_ms p95_ms"),r["max_peak_alloc_bytes"]] for r in perf if r["farm"]=="*"]),
        f"同一起点一次计算三个时距。以上耗时只测已加载投影上的计算，包含续段中位数，不含文件读取、训练、排队及网页。未重排路径独立执行，初排名逐次断言相同。重排步骤本身平均 {mean(float(v['rerank_ms']) for v in q):.3f} 毫秒。内存为每文件评估首格额外单测 tracemalloc 可跟踪分配峰值，不含常驻投影，检索探针测到排名为止。各探针结束后整个实验进程的 RSS 最大采样值 {max(int(r['rss']) for r in read('memory'))/2**20:.1f} MiB，不能归给单个算法。",
        "## 检索资格与泄漏检查",
        table("小时 通道 通过文件 可检索起点 额外检查片段",[
          [h,c,sum(not r["reason"] for r in rows),sum(int(r["searchable"]) for r in rows),sum(int(r["checked"]) for r in rows)]
          for h in ("6","24") for c in ("1","2") for rows in [[r for r in audit if r["hours"]==h and r["channels"]==c]]]),
        f"四方法抽样中按初排和重排分别检查返回项，同一片段可能被检查两次。自身匹配 {check['self']}/{check['returned']}，窗口重叠 {check['overlap']}/{check['returned']}，越过时间边界 {check['future']}/{check['returned']}，跨输入缺口 {check['gap']}/{check['returned']}。另按每文件和配置的首个可用评估格核验，详见 [eligibility.csv](eligibility.csv)。",
        f"隔离副本修改 {obs['follow']['modified_rows']} 个历史续段格及 {obs['future']['modified_rows']} 个查询后格。两次排名、证据区间与距离都不变，只有前者的续段卡变化。事件 36 缺口测试返回 {obs['gap']['returned']} 段。历史不足时返回 {obs['empty']['returned']} 段。",
        table("编号 用例 状态 证据",[[c["id"],c["title"],c["status"],"、".join(c["evidence"])] for c in acceptance["cases"]]),
        "## 结论与适用范围",
        "检索解释只针对同文件过去出现的走势。未引入故障结论或未来状态。相似度没有独立人工标签，不报告语义召回率。固定抽样未评估双通道及 24 小时的预测收益，也没有跨机组泛化或在线运行证据。",
        *[f"{b['horizon']} 分钟，{b['common']} 个配对样本。DTW 相对初排的 MAE 改善 {1-float(b['mae'])/float(a['mae']):+.2%}，相对持久性的改善 {gain(b)}。"
          for a,b in zip(head[2::4],head[3::4])]]
    write("RESULTS.md",report)
    def html(blocks):
        for s in blocks:
            if s.startswith("|"):
                yield "<div><table>"
                for i,line in enumerate(s.splitlines()):
                    if i==1:continue
                    tag="th" if i==0 else "td"
                    yield "<tr>"+"".join(f"<{tag}>{escape(cell)}</{tag}>" for cell in line.strip("|").split("|"))+"</tr>"
                yield "</table></div>"
            else:
                import re
                tag="h1" if s.startswith("# ") else "h2" if s.startswith("##") else "p"
                yield f"<{tag}>"+re.sub(r"\[([^\]]+)\]\(([^)]+)\)",r'<a href="\2">\1</a>',escape(s.lstrip("# ")))+f"</{tag}>"
    with (out/"M4验收报告.html").open("x",encoding="utf8") as f:
        f.write("""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>风电 SCADA · M4 验收</title>
<style>body{font:15px/1.8 system-ui;color:#15334b;max-width:1150px;margin:3% auto;padding:0 3%}a{display:inline-block;max-width:100%;overflow-wrap:anywhere;color:#006d66;margin-right:1em}body{overflow-wrap:anywhere}h1{font-size:25px;border-bottom:3px solid #098779}h2{font-size:19px;margin-top:2em}div{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:7px;white-space:nowrap;text-align:right;border-bottom:1px solid #dae3ed}th{background:#15354b;color:white}tr:nth-child(odd){background:#f0f6fa}img{width:100%}</style>""")
        f.write("".join(f'<a href="{p.name}">{p.name}</a>' for p in sorted(out.iterdir()) if p.suffix in [".csv",".md",".png",".json"]))
        f.write("".join(html(report+diagnostic)))
        f.write('<h2>桌面实测与后续走势</h2><img src="desktop-follow.png" alt="M4 实测">')
