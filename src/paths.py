"""只给新增审计与检索模块使用，科研脚本的历史配置保持不变。"""
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
CARE_ROOT = PROJECT / "data" / "raw" / "CARE_To_Compare"
FARM_C = CARE_ROOT / "Wind Farm C"
AUDIT = PROJECT / "reports" / "CARE_v1_Wind_Farm_C"
RAG_CACHE = PROJECT / ".rag_cache"
