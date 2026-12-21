"""进程内有界缓存。只保存向量或单对分数，任何时候都不保存允许集合、名次或结论。"""
from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock


class InferenceCache:
    def __init__(self, capacity: int = 4096):
        if capacity < 1:
            raise ValueError("容量必须为正")
        self.capacity = capacity
        self.values = OrderedDict()
        self.lock = Lock()

    def clear(self) -> None:
        with self.lock:
            self.values.clear()

    def compute(self, role: str, config: dict, query: str, passages: list[str],
                infer, stats: dict) -> list:
        """对模型版本、配置、查询和实际输入正文取摘要，仅批量推理未命中项。"""
        prefix = json.dumps([role, config, query], sort_keys=True, allow_nan=False).encode()
        keys = [sha256(prefix + b"\0" + text.encode()).digest() for text in passages]
        missing, results = [], [None] * len(keys)
        with self.lock:
            for i, key in enumerate(keys):
                if key in self.values:
                    results[i] = self.values[key]
                    self.values.move_to_end(key)
                else:
                    missing.append(i)
        stats[role] = dict(hits=len(keys)-len(missing), misses=len(missing))
        if missing:
            fresh = infer([passages[i] for i in missing])
            if len(fresh) != len(missing):
                raise ValueError("缓存推理数量不符")
            with self.lock:
                for i, value in zip(missing, fresh):
                    results[i] = self.values[keys[i]] = value
                    self.values.move_to_end(keys[i])
                    if len(self.values) > self.capacity:
                        self.values.popitem(last=False)
        return results
