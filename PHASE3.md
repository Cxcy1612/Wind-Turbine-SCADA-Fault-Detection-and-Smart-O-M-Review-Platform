# 基于多模型故障检测、RAG 与 LLM Agent 的风电机组智能运维系统

## Phase 3 本地检索与历史复核

从含 demo_rag.py 的项目目录启动。已用 Windows、Python 3.12.16、NumPy 2.3.5 和 CPU 版 ONNX Runtime 验证。本机原虚拟环境指向旧电脑，当前会话可按以下方式选择解释器。

```powershell
$runtime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python'
$env:Path = "$runtime;$env:Path"
$env:PYTHONUTF8 = '1'
python -V
python audit_phase2_raw.py
python build_vectors.py
python demo_rag.py --event-id 58 --query "为什么离线检测正常但 ConvAE 产生预警？" --mode hybrid --rerank
python demo_rag.py --event-id 36 --query "Event 36 的数据间断是否能够证明设备停机？" --mode dense
python evaluate_rag.py --rerank
python -m unittest wind_kb_phase2.test_kb -v
python -m unittest discover -s tests -v
```

已安装依赖并下载权重的机器不必重复安装。新机器使用独立 Python 3.12 环境执行以下两步。不要向同一个环境同时安装 CPU 和 GPU 版 ORT。

```powershell
python -m pip install -r requirements-rag.txt
python download_rag_models.py --rerank
```

单独执行下载脚本才会连接公开模型仓库。省略 --rerank 时仅下载编码器。推理不会将问题、事件或片段发送到远端。模型、SQLite 缓存和本机临时依赖分别位于 .rag_cache/models、.rag_cache/vectors.sqlite3 和 .rag_deps，均已从 Git 排除。项目原始时序和模型输出也需在本机单独保留。

### 模型及缓存

- 使用 BAAI/bge-m3 的 Xenova/bge-m3 量化 ONNX 转换，以及 Xenova/bge-reranker-base 量化 ONNX。src/knowledge/model_files.py 固定仓库、版本提交号和文件 SHA-256。原始 BAAI PyTorch 权重未安装。更新时同时核对下载器的大小和摘要。
- 默认 auto，支持 --device cpu 或 --device cuda。使用 CUDA 时需支持 CUDA 的 NVIDIA 设备、兼容的 CUDA/cuDNN、以 onnxruntime-gpu 替换 requirements-rag.txt 中的 onnxruntime。显式 CUDA 请求在 Provider 不可用时失败。量化算子实际分配取决于运行时，可能部分回落 CPU。本机未实测 CUDA。
- LocalONNX.batches 用分词器批量生成模型输入。BGEEmbedder.encode 满足原 Embedder 协议，以首 token 表示句子，默认批量 4、最大长度 256。passage 拼接标题、正文、已有关键词和解释。跨语言结果包含双语词表贡献。
- VectorCache.sync 只编码 KnowledgeRepository 审核快照。每条记录保存 chunk_id、doc_id、原文、Metadata、编码输入及其哈希、模型配置、维度和小端 float32 向量。模型版本、文件摘要、输入模板、推理环境、池化或批次参数变化会切换命名空间。相同配置下，只新增或重算输入变化的片段，单纯来源变更保留向量并更新元数据。删除的片段不再参与检索。历史命名空间仅作本地缓存，不按全库扫描召回。资料变更后重启进程并再次运行 build_vectors.py。
- 向量化包括两条默认禁用的文献案例，但召回前仍执行 Phase 2 过滤。历史 Word、原始 SCADA 行、事件真实类别和维修描述均不参与向量化。

### 检索流程和工具

原工具默认 bm25，保留原返回列表。可选 mode、threshold、recall_k、rrf_k、rerank、device。示例：

```python
from src.tools import search_sensor_knowledge, search_knowledge_base, search_historical_cases

search_sensor_knowledge("sensor_140_std 是什么？", mode="hybrid")
search_sensor_knowledge("高压电网第二相电压波动意味着什么？", mode="dense", top_k=5)
search_knowledge_base("如何区分传感器异常与真实设备故障？", mode="hybrid", rerank=True)
search_historical_cases("电压", event_id=58, mode="dense")
```

1. SearchEngine.search 为各路生成同一允许集合。执行审核、事件、机组、时间、Metadata 及精确编号筛选。历史案例库仍为空。as_of 仍只允许已确认可用时间的资料；完整上下文不提供在线预测模式。
2. bm25 沿用 Phase 2。dense 使用 NumpyBackend 对归一化向量做精确点积。threshold 仅控制向量一路，默认 -1 不主动拒绝低分匹配。VectorBackend 是后续可替换接口。所有后端都必须先限制候选。
3. hybrid 各取前 20，以 chunk_id 合并，逐路计入 1/(60 + 该路从 1 起算的排名)，缺席贡献为 0。同分按 chunk_id 排序。可用 --recall-k 和 --rrf-k 修改。默认返回 5 条。
4. 可选 BGEReranker 将问题与每条候选的标题、内容配对，对整个融合候选集计算 logit 后重排，再取前 5。rrf_rank、rerank_rank 和 rank_gain 分别表示前后排名和上升位次。score 保留 RRF 分数，重排依据是 rerank_score。两者都不是概率。
5. build_context 只读取一次 Phase 1 证据。保留历史融合判断。显式编号问题优先用原问题，其余按 Phase 2 取前三个重构特征扩展。time_gaps 只读先前审计的间断数据；间断本身不能证明停机。

### 实验与限制

evaluate_rag.py 生成独立的 reports/phase3/时间戳 目录，支持 --arms A B C D。D 需要 --rerank。每组保存开发集逐问题结果、六条纯问题查询以及七份事件上下文。P05 在 49、55 两个事件上分别复核。retrieval.stages 记录完整召回名次、分数、来源、耗时。纯问题与带事件测点扩展的问题输入不同，应分开解释。

原开发集只有 6 个问题，其中 5 个有非空候选。探索指标按文档首次出现去重，Precision 分母固定为 5，MRR 取首个候选相关文档的倒数排名，NDCG 使用二元相关性。无正例的查询只计入延迟，不将无匹配视作命中。计时为预热后逐题一次，含过滤、查询编码与排序，排除权重加载、事件读取和结果写盘。P95 为线性插值。开发候选并非独立标注，不能作为正式论文效果。测试集仅做结构和重叠检查。retrieval_pending_review.json 是另外 12 个待审核问题，先人工独立标注，再冻结正式实验集。
