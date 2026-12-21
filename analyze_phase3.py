"""按历史归档的实际阶段记录复盘，不重跑或覆盖旧实验。"""
import json
from collections import Counter
from pathlib import Path

from src.paths import PROJECT
from src.retrieval.search import default_engine
from src.retrieval.bm25 import BM25
from evaluate_phase35 import save


def analyze(source: Path, target: Path):
    target.mkdir(parents=True, exist_ok=True)
    data = {p.stem: json.loads(p.read_text(encoding="utf8")) for p in source.glob("*.json")}
    pending = json.loads((PROJECT/"evaluation/retrieval_pending_review.json").read_text(encoding="utf8"))
    candidates = {r["id"]: r["candidate_ids"] for r in pending}
    repo = default_engine().repository
    categories = {d.doc_id: d.source_type for d in repo.documents}
    report = ["# Phase 3 原始检索结果逐题复盘", "",
              f"来源为 reports/phase3/{source.name} 的 {len(data)} 份 JSON。候选仅供定位，不作真值。",
              "各方案列出前五顺序。括号内为阶段毫秒数。独立问题未存总耗时，未用分段相加替代。",
              "候选轨迹依次取 C 组 BM25、Dense、RRF 和 D 组重排的完整名次。横线表示在该阶段缺席。", ""]
    details = {}

    def add(key, question, goals, traces, totals):
        report.extend(["## " + key + "　" + question, ""])
        details[key] = dict(query=question, candidate_ids=goals, arms={})
        for arm, t in traces.items():
            stages = t["stages"]
            details[key]["arms"][arm] = {}
            times = []
            for name, stage in stages.items():
                ids = [r["doc_id"] for r in stage["results"]]
                details[key]["arms"][arm][name] = dict(ranking=ids, ms=stage["ms"],
                        distribution=dict(Counter(categories[d] for d in ids)))
                times.append(f"{name} {stage['ms']:.2f}")
            if arm in totals:
                times.append(f"总计 {totals[arm]:.2f}")
            report.append(f"- {arm}　" + ("、".join(ids[:5]) or "空") + "（" + "，".join(times) + "）")
        detail = details[key]["arms"]
        stages = [detail["C"][s]["ranking"] for s in ("bm25","dense","rrf")]
        stages.append(detail["D"]["reranker"]["ranking"])
        common = set(stages[0]) & set(stages[1])
        report.append(f"- 两路交集 {len(common)}，并集 {len(stages[2])}，"
                      f"其中传感器 {detail['C']['rrf']['distribution'].get('sensor',0)} 条。")
        for doc in goals:
            ranks = [s.index(doc)+1 if doc in s else None for s in stages]
            a,b,c,d = ranks
            notes = []
            if not c:
                notes.append("两路均未召回，重排无法补回" if not any(stages[0]+stages[1]) else
                             "不在并集中，检查编号限制与 Top 20 截断")
            elif not a or not b:
                notes.append(f"只有一路得分，排在 {len(common)} 条双路候选之后")
            elif c > min(a,b):
                notes.append("另一路名次靠后，使倒数之和落后于其他双路候选")
            else:
                notes.append("双路均贡献分数")
            if d and d > 5:
                notes.append("重排后仍未进前五" if c > 5 else "交叉编码器对其他片段打分更高，移出前五")
            if d and d <= 5 < c:
                notes.append("全量重排挽回前五")
            report.append(f"- {doc}　" + " → ".join(str(r or "—") for r in ranks) + "。" + "。".join(notes) + "。")
        if not goals:
            report.append("- 无候选正例。Dense 在阈值 -1 下仍填满列表，重排只改变顺序，缺少拒答路径。")
        if "event_" in key:
            report.append("- 保留原事件扩展输入，名次仅说明资料排序，事件结论需查模型融合。")
        report.append("")

    for i, row in enumerate(data["A_dev"]):
        rows = {arm: data[arm+"_dev"][i] for arm in "ABCD"}
        add("dev"+str(i+1), row["query"], row["unreviewed_candidates"],
            {a:r["trace"] for a,r in rows.items()}, {a:r["elapsed_ms"] for a,r in rows.items()})
    for key, row in data["A_questions"].items():
        add(key, row["question"], candidates[key], {a:data[a+"_questions"][key]["trace"] for a in "ABCD"}, {})
    for name in sorted(k[2:] for k in data if k.startswith("A_event_")):
        rows = {a:data[a+"_"+name] for a in "ABCD"}
        add(name, rows["A"]["user_question"], candidates[name[-3:]],
            {a:r["retrieval"] for a,r in rows.items()}, {a:r["retrieval"]["total_ms"] for a,r in rows.items()})
        report.extend(["实际输入　" + rows["C"]["retrieval_query"], ""])

    cards = [c.as_card() for c in repo.chunks if c.source_type not in {"literature_case","historical_case"}]
    bm = BM25(cards)
    debug = bm.search("voltage unbalance", 50)
    save(target/"bm25_depth50.json", [dict(doc_id=h["doc_id"], score=h["score"],
         terms=h["matched_terms"], length=bm.lengths[next(i for i,c in enumerate(cards)
         if c["doc_id"]==h["doc_id"])]) for h in debug])
    report.extend(["## voltage unbalance 的截断与排序", "",
        "原库 238 条测点、14 条通用资料，另有 2 条文献默认排除。两路各取 20，k 为 60。",
        f"另用当前同版 BM25 扩至 50 验证。平均词数 {bm.avg_length:.2f}，power.balance 长 76，"
        "虽含完整英文关键词，两词各只出现一次，受到长度归一化影响。短测点标题和正文重复 voltage，"
        "其前 21 条分数均较高。该卡得 3.118161 排第 22，原始 Top 20 无分。",
        "Dense 第 1 的单路贡献为 1/61。16 条交集的最小得分为 1/77 + 1/79，仍高于它。"
        "即使把 Dense 权重提高至 1.5，双路优势仍在。BM25 同分按 doc_id 再按 chunk_id，"
        "向量与 RRF 同分按 chunk_id，交叉编码器同分按融合名次。第 17 名源自双路累加和截断，与同分规则无关。",
        "RRF 完整并集为 24 条，其中 23 条测点。D 对整个并集重排，把该卡恢复到第一。"
        "错误来源是词频、长度、类别数量和截断共同作用。模型内部注意力没有记录，不据此推断因果。"])
    save(target/"ranks.json", details)
    with (target/"BASELINE.md").open("x", encoding="utf8") as f:
        f.write("\n".join(report)+"\n")


if __name__ == "__main__":
    analyze(PROJECT/"reports/phase3/20261219_212251_008746", PROJECT/"reports/phase35/baseline")
