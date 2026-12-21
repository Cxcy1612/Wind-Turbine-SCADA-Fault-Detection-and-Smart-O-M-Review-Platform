"""固定公开 ONNX 转换版本，下载器只读取此清单，不接触项目数据。"""
from ..paths import RAG_CACHE

MODELS = {
    "encoder": ("Xenova/bge-m3", "4de13258303883538bd53b696b452bf8099f0858", {
        "tokenizer.json": "6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790",
        "onnx/model_quantized.onnx": "0826f8c1ab9edf1801db86c61919d4d108e8bfc0b809ec823ad366882ff0b77d",
    }),
    "reranker": ("Xenova/bge-reranker-base", "280bcc27a84e0b898c251e06fddb25171bd9b101", {
        "tokenizer.json": "48564c5c7d3fa64d85d95e65414a542385f88b0f128fd8d4163fd7a57f2be05c",
        "onnx/model_quantized.onnx": "dd98f3e67837d23210a6b7550c08cced4f61845b940ac45be3565840a10f3244",
    }),
}


def local_dir(role: str):
    name, revision, _ = MODELS[role]
    return RAG_CACHE / "models" / name / revision
