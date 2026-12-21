"""本地 ONNX 推理与增量向量存储。输入只接受知识片段，绝不扫描原始数据目录。"""
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from typing import Sequence

import numpy as np

from ..paths import PROJECT, RAG_CACHE
from .model_files import MODELS, local_dir
from .schemas import Chunk, Embedder


def normalize(rows) -> np.ndarray:
    """每行独立 L2 归一化。拒绝非有限值和零向量，以免污染排序。"""
    x = np.asarray(rows, dtype=np.float32)
    if x.ndim != 2 or not np.isfinite(x).all():
        raise ValueError("向量必须是有限二维矩阵")
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or np.any(norms <= 0):
        raise ValueError("无效向量范数")
    return x / norms


class LocalONNX:
    """编码器和交叉编码器共用的离线推理环境。显式 CUDA 请求不可静默降级。"""

    def __init__(self, role: str, device: str = "auto", batch_size: int = 4, max_length: int = 256):
        if device not in {"auto", "cpu", "cuda"} or batch_size < 1 or max_length < 8:
            raise ValueError("推理参数无效")
        deps = str(PROJECT / ".rag_deps")
        if Path(deps).is_dir() and deps not in sys.path:
            sys.path.append(deps)
        import onnxruntime as ort
        import tokenizers
        providers = ort.get_available_providers()
        cuda = "CUDAExecutionProvider"
        gpu = device == "cuda" or (device == "auto" and cuda in providers)
        if gpu and cuda not in providers:
            raise RuntimeError("缺少 CUDA Provider，请检查 onnxruntime-gpu 或选择 cpu")
        folder = local_dir(role)
        model, revision, hashes = MODELS[role]
        for filename, expected in hashes.items():
            path = folder / filename
            if not path.is_file():
                raise FileNotFoundError(f"缺少 {role}，请运行 python download_rag_models.py --rerank")
            with path.open("rb") as h:
                if hashlib.file_digest(h, "sha256").hexdigest() != expected:
                    raise ValueError(f"{role} 模型文件校验失败")
        self.tokenizer = tokenizers.Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_length)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.inter_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        self.session = ort.InferenceSession(str(folder / "onnx/model_quantized.onnx"), opts,
                                           providers=([cuda] if gpu else []) + ["CPUExecutionProvider"])
        if gpu and cuda not in self.session.get_providers():
            raise RuntimeError("CUDA 初始化失败")
        self.batch_size = batch_size
        self.config = dict(model=model, revision=revision, sha256=hashes,
                           runtime=ort.__version__, tokenizer=tokenizers.__version__,
                           batch_size=batch_size, max_length=max_length,
                           device=self.session.get_providers()[0], pooling="cls" if role == "encoder" else "logit")

    def batches(self, inputs):
        """单句用于向量化，二元组由分词器拼成查询与候选的联合输入。"""
        for i in range(0, len(inputs), self.batch_size):
            batch = self.tokenizer.encode_batch(list(inputs[i:i + self.batch_size]))
            fields = {"input_ids": "ids", "attention_mask": "attention_mask", "token_type_ids": "type_ids"}
            feed = {x.name: np.asarray([getattr(t, fields[x.name]) for t in batch], dtype=np.int64)
                    for x in self.session.get_inputs()}
            yield self.session.run([self.session.get_outputs()[0].name], feed)[0]


class BGEEmbedder(LocalONNX):
    """符合 Embedder 协议。BGE-M3 的 dense 表示取首 token，再归一化。"""

    def __init__(self, device: str = "auto", batch_size: int = 4, max_length: int = 256):
        super().__init__("encoder", device, batch_size, max_length)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 1024), dtype=np.float32)
        outputs = [x[:, 0, :] if x.ndim == 3 else x for x in self.batches(texts)]
        return normalize(np.concatenate(outputs))


def passage(chunk: Chunk) -> str:
    """保留原始英文描述与已有中英文关键词。文档来源和审核元数据不作为检索正文。"""
    return "\n".join(x for x in (chunk.title, chunk.content, " ".join(chunk.keywords),
                                  chunk.interpretation) if x)


class VectorCache:
    """每个模型配置对应独立命名空间。只对变化的编码文本重算，元数据修改可复用。"""

    def __init__(self, path: Path = RAG_CACHE / "vectors.sqlite3"):
        self.path = path
        self.stats = {}

    def sync(self, chunks: Sequence[Chunk], encoder: Embedder, config: dict) -> np.ndarray:
        if not chunks:
            raise ValueError("知识库为空")
        model = json.dumps(dict(config, normalization="L2", template="passage-v1"),
                           sort_keys=True, ensure_ascii=False, allow_nan=False)
        key = hashlib.sha256(model.encode()).hexdigest()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=60)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS vectors (
                namespace TEXT, chunk_id TEXT, doc_id TEXT, metadata TEXT, original TEXT,
                input_text TEXT, input_hash TEXT, model TEXT, dim INTEGER, vector BLOB,
                PRIMARY KEY(namespace, chunk_id))""")
            old = {cid: (digest, vec, dim) for cid, digest, vec, dim in db.execute(
                "SELECT chunk_id,input_hash,vector,dim FROM vectors WHERE namespace=?", (key,))}
            inputs = [passage(c) for c in chunks]
            digests = [hashlib.sha256(t.encode()).hexdigest() for t in inputs]
            vectors, pending = {}, []
            for i, c in enumerate(chunks):
                cached = old.get(c.chunk_id)
                if cached and cached[0] == digests[i] and len(cached[1]) == cached[2] * 4:
                    vectors[i] = np.frombuffer(cached[1], dtype="<f4")
                else:
                    pending.append(i)
            if pending:
                fresh = normalize(encoder.encode([inputs[i] for i in pending]))
                if len(fresh) != len(pending):
                    raise ValueError("编码返回数量错误")
                vectors.update(zip(pending, fresh))
            matrix = normalize(np.stack([vectors[i] for i in range(len(chunks))]))
            # 缓存仅服务当前审核快照。旧记录不能绕过本次的访问控制。
            active = {c.chunk_id for c in chunks}
            db.executemany("DELETE FROM vectors WHERE namespace=? AND chunk_id=?",
                           [(key, cid) for cid in old.keys() - active])
            for i, c in enumerate(chunks):
                db.execute("""INSERT INTO vectors VALUES (?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(namespace,chunk_id) DO UPDATE SET
                    doc_id=excluded.doc_id,metadata=excluded.metadata,original=excluded.original,
                    input_text=excluded.input_text,input_hash=excluded.input_hash,
                    dim=excluded.dim,vector=excluded.vector
                    WHERE vectors.metadata!=excluded.metadata OR vectors.input_hash!=excluded.input_hash
                    OR length(vectors.vector)!=length(excluded.vector)""",
                    (key, c.chunk_id, c.doc_id, json.dumps(asdict(c), ensure_ascii=False),
                     c.content, inputs[i], digests[i], model, matrix.shape[1], matrix[i].astype("<f4").tobytes()))
        self.stats = dict(namespace=key, encoded=len(pending), reused=len(chunks)-len(pending),
                          total=len(chunks), dimensions=matrix.shape[1], config=config)
        return matrix
