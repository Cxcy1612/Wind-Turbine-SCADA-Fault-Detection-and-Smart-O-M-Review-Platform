"""提取自 wind_kb_phase2 的单一 BM25 实现，两个入口共用。"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter

WORDS = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*|[\u4e00-\u9fff]+")
STOP = {"of", "a", "to", "the", "in", "is", "and", "如何", "什么", "是否", "怎么",
        "需要", "哪些", "为何", "为什么", "一个", "能否", "代表", "可以", "说明", "解释"}


def tokenize(text: str) -> list[str]:
    """中文用相邻双字，英文保留标识符。传感器编号不直接映射到物理量。"""
    terms = []
    for term in WORDS.findall(unicodedata.normalize("NFKC", text).lower()):
        if "\u4e00" <= term[0] <= "\u9fff":
            terms.extend(term[i:i+2] for i in range(len(term)-1) if term[i:i+2] not in STOP)
        elif not term.isdigit() and len(term) > 1 and term not in STOP:
            terms.append(term)
            match = re.fullmatch(r"((?:sensor|wind_speed|power|reactive_power)_\d+)_(avg|std|min|max)", term)
            if match:
                terms.extend(match.groups())
    return terms


class BM25:
    """仅对本次允许访问的片段统计词频，隔离被排除的资料。"""
    def __init__(self, cards: list[dict]):
        self.cards = cards
        self.tf = []
        self.df = Counter()
        self.lengths = []
        for row in self.cards:
            # 检索标题、关键词和原理。使用边界随证据一并返回，无需靠限制性用词召回。
            body = " ".join([row["title"], *row["keywords"], row["text"]])
            counts = Counter(tokenize(body))
            self.tf.append(counts)
            self.lengths.append(sum(counts.values()))
            self.df.update(counts.keys())
        self.avg_length = sum(self.lengths) / max(1, len(self.cards)) or 1.0

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        """返回匹配片段及原始分数。BM25 分数只能用于此查询的排序。"""
        if not isinstance(query, str) or not query.strip():
            raise ValueError("查询不能为空")
        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise ValueError("top_k 必须是 1 到 50 的整数")
        k1, b = 1.2, 0.75
        n, scores = len(self.cards), []
        terms = set(tokenize(query))
        for i, counts in enumerate(self.tf):
            matched = sorted(terms.intersection(counts))
            if not matched:
                continue
            norm = k1 * (1 - b + b * self.lengths[i] / self.avg_length)
            score = 0.0
            for term in matched:
                df = self.df[term]
                idf = math.log1p((n - df + 0.5) / (df + 0.5))
                tf = counts[term]
                score += idf * tf * (k1 + 1) / (tf + norm)
            scores.append((score, i, matched))
        scores.sort(key=lambda r: (-r[0], self.cards[r[1]]["doc_id"], self.cards[r[1]].get("chunk_id", "")))
        return [
            {**self.cards[i], "score": round(score, 6), "matched_terms": matched}
            for score, i, matched in scores[:top_k]
        ]
