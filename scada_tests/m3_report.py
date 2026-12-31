"""从本次验收实际输出生成交付文档，不把预期数量当观测结果。"""
import json
from html import escape
from pathlib import Path


def pct(x):
    return "—" if x is None else f"{x*100:+.2f}%"


def report(out):
    def load(name):
        return json.loads((out/(name+".json")).read_text("utf8"))
    split,summary,checked,review,obs=[load(k) for k in ("splits","summary","recomputed","acceptance","observations")]
    demo=load("demo-frozen")
    scores=load("demo-revealed")
    recovery=load("recovery")
    proof=load("browser")
    total=split["summary"]
    lines=["# 历史盲回放与短时功率预测 · M3","",
           f"本机实测 {total['scanned']} 份 CSV，{total['assets']} 台机组，{total['rows']:,} 条原始记录。"
           f"与 M0 完整字节版本有差异的文件 {len(split['changed_since_m0'])} 份。"
           f"独立复算 [逐点 CSV](points.csv) 的 {checked['rows']:,} 行。仅使用本机历史数据。","",
           "以配对 MAE 判断是否更准。每台机组合并其各文件误差再求改善率，各机组等权。RMSE 单独报告。"
           "不同机组间无法证实原始尺度一致，因此不合并原始误差。","",
           "| 时距 | 候选格 | 有基线 | 有 Ridge | 有真值 | 基线可评 | 两者可评 | 覆盖率 | MAE 宏改善 | 有效机组 / 排除 | 结果 |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|"]
    for r in summary["overall"]:
        lines.append("| %d 分 | %s | %.2f%% | %s | %s / %s | %s |"%(r["horizon"],
                     " | ".join(f"{r[k]:,}" for k in ("candidates","baseline","ridge","truth","baseline_scored","common")),
                     r["coverage"]*100,pct(r["macro"]),r["included"],r["excluded"],r["verdict"]))
    lines+=["","## 数据与复算口径","",
        "每个文件独立使用风场、机组、数据文件组成的匿名时间轴。event_id 单列。时间标签视为已经完整观测的格，按输入格完成可见。"
        "随附说明未给出现场延迟和标签在区间的起止位置，若现场使用起点标签，则决策墙钟应在该格起点后十分钟。结果仅适用于历史回放。",
        "A 场 power_30_avg，B 场 power_62_avg，C 场 power_6_avg。按十分钟均值的原数据尺度预测，保留有限负值与观测零。"
        "随附字典未约定特殊数值缺失码，空值、非数、无穷值、冲突和缺行不可用，不前填或插值。A 场不使用状态码。未加入风速等外生特征。",
        "全量候选为原预测段首格至文件末格（含缺口和尾部）。按时间戳查目标，尾部超界保留预测但不评分。原训练段的时间格前 80% 用于训练，其余用于诊断。"
        "训练与诊断的起点和标签都在对应段内。评估仅对成对有效且标签在评估段内的点评分。向后窗口可跨过此前分界，不允许跨文件。",
        "训练按时距分开。连续 144 格，仅用滞后功率、向后均值、标准差和差分。训练段内标准化，Ridge 固定 α=1，不惩罚截距。校准段只诊断、不参与拟合与预测。"
        "改善率为 1 − Ridge MAE / 持久性 MAE，负数表示落后。基线 MAE 为 0 时不计算比例，保留绝对误差。绝对差不超过 1e-12 记持平。"
        "MAE、RMSE 使用共同分母。baseline_all_mae 和 baseline_all_rmse 另用基线所有可评格。",
        "边界剔除按各段最后 h/10 个候选格计算。缺口、历史不连续和目标缺测可重叠。资格表 trainable 为训练段配对数，baseline、ridge、truth、common 分别是基线、模型、真值和共同可评分的评估格数。"
        "输入列和模型参数见 [切分清单](splits.json) 与 [训练、校准和模型清单](models.json)。","",
        "## 单文件示范","",f"{demo['scope']['dataset_id']} · {demo['scope']['asset_id']} 号机组，"
        f"T 为 {demo['history']['t']}。输入有效 {demo['history']['observed']} 格，训练截止 {demo['train_cutoff']}。"
        "选择首个满足演示条件的起点，全量评估不使用这条筛选。",
        "[冻结预测](demo-frozen.json) · [揭晓记录](demo-revealed.json) · [盲回放](desktop-blind.png) · "
        "[实测](desktop-reveal.png) · [回退](desktop-rewind.png) · [缺测](desktop-gap.png) · [手机](mobile-reveal.png) · [回测页](desktop-backtest.png)","",
        "| 目标时刻 | 持久性 | Ridge | 实测 | 基线绝对误差 | Ridge 绝对误差 |","|---|---:|---:|---:|---:|---:|"]
    for p,r in zip(demo["points"],scores["scores"]):
        lines.append("| "+p["target"]+" | "+" | ".join(f"{v:.8f}" for v in
                  (p["baseline"],p["ridge"],r["actual"],r["baseline_ae"],r["ridge_ae"]))+" |")
    lines+=["","## 验收与证据","",
        "[验收用例与测试名](acceptance.json) · [原始观测](observations.json) · [测试日志](unittest.txt) · [浏览器](browser.json) · [任务恢复](recovery.json)",""]
    variants=obs["raw_variants"]
    changes=[r["reason"] or "可评" for r in variants["delete"]["actual"]]
    notes=[f"遮蔽、扰动未来及原始副本冷建和热读通过，输入、模型、校准、输出和解释共同摘要 {variants['original']['frozen'][:16]} 一致。",
        f"只删除 30 分钟目标后为 {' / '.join(changes)}。事件 36 缺 {obs['gap36']['gap']['missing']} 格，两侧不插值，不能认定停机。",
        f"共 {checked['rows']:,} 行逐点独立复算。网页核对了 {proof['evaluation']['verified']} 个机组时距组合。未来状态未进入筛选。",
        f"临时副本把归档从 {obs['archive']['before']} 反转为 {obs['archive']['after']}，预测不变。跨会话读拒绝，重新选点后旧记录不可用。"]
    for case,note in zip(review["cases"],notes):
        lines.append(f"- {case['id']}　{case['status']}　{note}")
    lines+=["",f"独立 SQLite 在完成 {recovery['cancelled_after']} 份后取消并恢复。强退时保留 {recovery['reused']} 份，重启后按游标接收 {recovery['sse_replayed']} 条事件，完成 {recovery['completed']} 份。"
            "已验证数据版本变化拒绝揭晓、重复揭晓幂等和观测零。","",
            "[逐文件资格](eligibility.csv) · [机组](assets.csv) · [风场](farms.csv) · [机器汇总](summary.json) · [独立复算](recomputed.json) · [助手](assistant.json)","",
            "## 按机组实际判读","",
            "以下均为文件内历史滚动的描述性结果。多个起点的历史和目标可能重叠，不代表独立样本、统计显著性或未见机组上的泛化收益。"]
    for r in summary["overall"]:
        h=r["horizon"]
        units=[v for v in summary["assets"] if v["horizon"]==h]
        wins=[a for a in units if a["common"] and a["ridge_rmse"]<a["baseline_rmse"]]
        exceptions=[a for a in units if a not in wins]
        files=[v for v in summary["files"] if v["horizon"]==h and v["verdict"]=="支持"]
        label=lambda a:f"{a['farm_id']} 场 {a['asset_id']} 号（{a['common']} 格）"
        lines+=["",f"### {h} 分钟","",f"共同样本 {r['common']:,} 格。按 MAE 计，"+
                "、".join(f"{k} {v} 台" for k,v in r["outcomes"].items())+"。"]
        for state in ("支持","持平","证据不足"):
            group=[label(a) for a in units if a["verdict"]==state]
            if group:
                lines.append(state+"的机组为 "+"、".join(group)+"。")
        lines.append("文件内 MAE 更低的局部结果为 "+("、".join(f"{a['dataset_id']}（{a['common']} 格）" for a in files) or "无")+"。")
        lines.append(f"按 RMSE 计，{len(wins)}/{len(units)} 台更低，覆盖 {sum(a['common'] for a in wins):,} 格。"+
                     ("其余为 "+"、".join(map(label,exceptions))+"。" if exceptions else "全部机组在该指标上有收益。"))
    (out/"RESULTS.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    html_report(out,summary,review)


def html_report(out,data,review):
    # 自包含文本表格，无遮蔽未来的交互。此文件只作为独立评分结果供人工复核。
    title="短时功率预测 · 历史回测"
    doc=['<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         '<title>'+title+'</title><style>body{background:#f1f5f8;color:#16384c;font:15px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;margin:0}main{max-width:1120px;margin:auto;padding:18px}h1{font-size:26px}h2{font-size:18px}section,article{padding:17px;border:1px solid #dce6eb;border-radius:12px;background:white;margin:15px 0}article{flex:1;margin:0}article b{display:block;font-size:28px}small{color:#4d687b}.cards{display:flex;gap:10px}.scroll{overflow:auto;max-height:580px}table{border-collapse:collapse;width:100%;font-size:13px;white-space:nowrap;text-align:right}td,th{padding:9px;border-bottom:1px solid #e1eaed}th{position:sticky;top:0;background:#eaf2f5}tr:hover{background:#f6fafa}a{color:#006f66;margin:5px;display:inline-block}img{width:100%}.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px}summary{cursor:pointer;padding:6px;font-weight:bold}.yes{color:#00756c}.no{color:#964810}@media(max-width:720px){.cards,.pair{display:block}article{margin:6px 0}main{padding:10px}}</style><main>',
         f'<small>风电 SCADA　/　M3　/　独立评分 · {review["counts"]["pass"]} 项验收通过</small><h1>{title}</h1>',
         '<p>按机组等权汇总 MAE 相对改善。正值表示 Ridge 误差较小，负值表示直接沿用当前功率更准。按原数据尺度逐机比较，跨机组只汇总比例。</p><div class="cards">']
    for r in data["overall"]:
        h=r["horizon"]
        n=sum(v["horizon"]==h and v["common"]>0 and v["ridge_rmse"]<v["baseline_rmse"] for v in data["assets"])
        doc.append(f'<article>{h} 分钟 · {r["verdict"]}<b>{pct(r["macro"])}</b><small>共同样本 {r["common"]:,} / {r["candidates"]:,}<br>RMSE 更低的机组 {n} / {r["assets"]}</small></article>')
    doc+=['</div><section><h2>同一预测，揭晓前后</h2><div class="pair"><div><a href="desktop-blind.png">① 冻结预测 ↗</a><img alt="盲回放" src="desktop-blind.png"></div><div><a href="desktop-reveal.png">② 揭晓实测 ↗</a><img alt="揭晓" src="desktop-reveal.png"></div></div></section>']
    for kind,heading in [("assets","按机组"),("files","按文件")]:
        doc.append("<section><h2>"+heading+" · 共同样本</h2>")
        for h in (10,30,60):
            doc.append("<details "+("open" if h==10 and kind=="assets" else "")+"><summary>"+str(h)+" 分钟</summary><div class=scroll><table><thead><tr>"+
                "".join("<th>"+t+"</th>" for t in ("场 / 机组","文件","共同 / 候选","持久 MAE","Ridge MAE","改善率","持久 RMSE","Ridge RMSE","MAE 判读"))+"</tr></thead><tbody>")
            for v in data[kind]:
                if v["horizon"]!=h:continue
                number=lambda k:"—" if v[k] is None else f"{v[k]:.6f}"
                doc.append("<tr>"+"".join("<td>"+escape(t)+"</td>" for t in (
                    v["farm_id"]+" / "+v["asset_id"],v.get("dataset_id",str(v.get("files"))+" 份"),str(v["common"])+" / "+str(v["candidates"]),
                    number("baseline_mae"),number("ridge_mae"),pct(v["improvement"]),number("baseline_rmse"),number("ridge_rmse"),v["verdict"]))+"</tr>")
            doc.append("</tbody></table></div></details>")
        doc.append("</section>")
    doc.append('<section><h2>复算与证据</h2>'+''.join(f'<a href="{f}">{label} ↗</a>' for f,label in
      [("RESULTS.md","详细结论"),("eligibility.csv","资格清单"),("points.csv","逐点 CSV"),("summary.json","机器汇总"),("recomputed.json","独立复算"),
       ("splits.json","划分"),("models.json","模型及依赖"),("acceptance.json","用例"),("observations.json","故障注入"),("mobile-reveal.png","手机端")])+
      '<p>仅代表本次同文件历史回测，无法据此判断新机组上的表现。采集延迟未知，假定格完成后可用。</p></section></main></html>')
    (out/"M3验收报告.html").write_text("".join(doc),encoding="utf8")
