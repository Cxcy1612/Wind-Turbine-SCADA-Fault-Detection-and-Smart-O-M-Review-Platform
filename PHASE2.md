# Phase 2 风电知识库与事后复核

在 wind_farm_fault_detection 根目录运行。只使用 Python 标准库。本次使用 3.12.16。若终端仍指向失效的旧虚拟环境，可在 PowerShell 临时设置以下路径。

```powershell
$runtime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python'
$env:Path = "$runtime;$env:Path"
$env:PYTHONUTF8 = '1'
python -m unittest wind_kb_phase2.test_kb -v
python -m wind_kb_phase2 --query "RMS 电压标准差"
python -m wind_kb_phase2 --event-id 58
python -m wind_kb_phase2 --event-id 49
python -m wind_kb_phase2 --event-id 55
python -m wind_kb_phase2.check_project
python -m src.knowledge.knowledge_repository
python demo_rag.py --event-id 58 --query "为什么这些电压传感器异常？"
python audit_phase2_raw.py
python -m unittest discover -s tests -v
```

## 入口与文件

- 原包缺少的 wind_kb_phase2/__main__.py 已补齐。run 读取摘要，main 解析参数。bridge.event_summary 和 make_query 保留原行为。原包默认只查 14 条通用卡，--include-cases 另含两条文献案例。retrieval.py 负责 read_cards 白名单、card_document 字段映射和 KnowledgeIndex 兼容接口。BM25 已抽取至 src/retrieval/bm25.py，旧包也需与 src 一起使用。包内 .gitignore 只放行原有 data/cards.jsonl，未修改卡片和根忽略规则。
- 新入口 demo_rag.py 调用 src/context/context_builder.py 的 build_context。先通过 Phase 1 的 get_event_evidence 读取一次完整证据，复用 bridge 从前三个特征组装问题。独立保留 event_evidence、retrieval_query、keywords、knowledge、knowledge_sources 和 limitations。原始判断不会写回。无测点且无问题则返回空列表。无测点但有问题仍可查通用原理。
- src/tools/knowledge_tools.py 将 src/retrieval/search.py 的三个函数导出，src/tools/__init__.py 统一提供接口。SearchEngine.search 在建立索引前做隔离，default_engine 缓存本进程的库快照。修改资料后重启 Python 进程。
- audit_phase2_raw.py 的 boundaries 抽查原始分号 CSV 的列名和首尾行，read_metadata 读取元数据，audit_raw 输出计数。原始时序和标签不参与建库。
- tests/test_knowledge.py 验证格式、去重、来源和审核，test_retrieval.py 验证检索、时间及案例隔离，test_context.py 验证全部 58 个历史事件。evaluation/retrieval_dev.json 和 retrieval_test.json 各 6 条。candidate_ids 是初拟候选，空数组是预期无关问题。测试集只检查格式、问题不重叠及编号存在，不用来调参或宣称检索质量。

## 建库与新增资料

src/knowledge/schemas.py 的 Document 与 Chunk 为不可变记录。解析数字编号时 normalize_id 去掉前导零。parse_time 要求时间精确到分钟。Chunk 在文档字段上增加 chunk_id，as_card 转换成 BM25 的输入格式。Embedder.encode 只声明批量编码协议。当前没有向量或生成模型。

loaders.load_cards 读取原始 16 张卡。load_sensors 复用 Phase 1 字典读取 238 个 C 场基础信号，保留物理描述、原单位和统计类型，补充少量中英文术语。文档号为风场和基础编号的组合。原卡片和字典均只有一份，运行时转为内存文档。无来源时间不填充猜测值。

load_file 支持 UTF-8 的 TXT、MD、Markdown、JSON 对象或数组、JSONL。纯文本默认使用相对文件名作来源。结构化文档要求 content，支持 doc_id、source、source_type、source_url、title、section、keywords、interpretation、farm_id、asset_id、sensor_id、component、event_id、timestamp、available_at、scope。origin 由加载器记录。未知字段会被拒绝。

新增材料按类别放到 knowledge_base/general、sensor、manuals、historical_cases。四个目录分别对应 general、sensor、manual、historical_case。先人工检查来源、授权、内容、事件关联、标签与时间。审核通过后将相对 knowledge_base 的路径及文件 SHA-256 小写十六进制值作为键值对登记到 approved.json。approved_documents 只读取登记且摘要相同的文件。该清单是本地审核记录，不能代替人工审核。原包卡片和 Phase 1 字典为明确的内置来源，不经过此扩展清单。

KnowledgeRepository 拒绝重复 doc_id，按 NFKC、大小写和空白规范化后的全文去重，duplicates 保留被跳过的来源。split_document 默认上限 600 字符，重叠 60 字符，优先在后半段句末或换行处切分，片段编号示例为 power.rms#0001。当前 254 份短文档各产生一个片段，重复数 0。文档统计可用 stats 查询。

## 检索与使用限制

```python
from src.tools import search_knowledge_base, search_sensor_knowledge, search_historical_cases

search_knowledge_base("电压不平衡", 3, filters={"source_type": "general"})
search_sensor_knowledge("sensor_140_std", filters={"farm_id": "C"})
search_historical_cases("电压", event_id=58)
```

tokenize 使用中文双字、英文单词和带统计后缀的标识符。仅查询一个编号时精确匹配基础信号。混合查询中若存在编号，只在指定的传感器文档和其他允许的资料中检索。BM25 对标题、关键词、正文评分，k1 为 1.2，b 为 0.75。词项权重为 log(1 + (N - df + 0.5)/(df + 0.5))。分数按降序排列，同分按文档号、片段号排序。不同查询或候选库之间不可直接比较分数。

通用入口永远不返回项目历史案例。历史入口依赖当前事件元数据，只允许同场其他机组、不同事件、发生时间更早的审核资料。已知可用时间晚于事件起点的案例排除。无可用时间只允许事后复核。传入 as_of 后，allowed_time 额外要求 time_verified、可比较的时区、available_at 不晚于截止时间以及已知 timestamp 早于截止时间。现有 254 条无已验证可用时间，因此实时过滤后全为空。完整事件上下文不支持实时请求。

## 本次核验

- 原包 13 项，项目 31 项（含 Phase 1 的 14 项）全部通过。58 个真实事件均与保存的融合状态及解释一致。36 个有测点排名，22 个无排名。关键词命中数只说明流程连通。全部片段及 58 个上下文均检查了受限信息和事后描述的完整复制，不能保证识别语义改写。
- Event 58 查询“为什么这些电压传感器异常？”的前五项依次为 ae.error、C.sensor_139、C.sensor_140、power.rms、power.balance。原判断 review_required。Event 49 为 normal，Event 55 为 anomaly，后两者无预警期排名。
- 历史 Word 报告中 9、35 可提取正文，18、47、55、78、79 为图片型，抽看首张图片已见事件标签、事后描述或故障分析。七份均未通过入库审查，未导出到知识库。
- 新上传数据核验时 A 场 22 份、B 场 15 份，事件表编号与文件名对应。C 场可见 35 份时序，缺 23 份及两张元数据表。35 份首尾机组、基础信号集合、时间跨度均与已有输出相符，首尾时间戳 0 份完全一致。数据说明提示时间已匿名化。没有假设偏移原因或自动对齐。以 audit_phase2_raw.py 的最新结果为准。完整事件验收基于已有 58 份实验结果，未逐行验证原始时序。
