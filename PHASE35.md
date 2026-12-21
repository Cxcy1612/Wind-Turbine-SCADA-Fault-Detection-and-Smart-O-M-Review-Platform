# Phase 3.5 风电运维检索与证据校验

只做本地历史复核。没有生成式模型或自动维修建议。请打开含 demo_rag.py 的项目根目录。复用 Phase 3 的 .rag_deps、.rag_cache/models 和向量索引，未增加依赖。

- [逐题复盘与原始档案定位](reports/phase35/baseline/BASELINE.md)　[分阶段全排名](reports/phase35/baseline/ranks.json)　[BM25 扩深诊断](reports/phase35/baseline/bm25_depth50.json)
- [重复实验结果、逐题 JSON、回归与耗时](reports/phase35/20261219_214324_643877/RESULTS.md)　[汇总 JSON](reports/phase35/20261219_214324_643877/summary.json)
- [人工审核草稿](evaluation/review_phase35.json)

## 在 VS Code 复现

Windows PowerShell 下使用已验证的本地解释器。环境变量只对当前终端生效。

```powershell
$runtime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python'
$env:Path = "$runtime;$env:Path"
$env:PYTHONUTF8 = '1'
python -B demo_rag.py --event-id 58 --query "为什么需要人工复核？" --mode auto
python -B demo_rag.py --event-id 58 --query "voltage unbalance" --mode hybrid --fusion weighted --w-bm25 1 --w-dense 1.5 --expand
python -B demo_rag.py --event-id 36 --query "数据间断能够证明停机吗？" --mode auto
python -B demo_rag.py --event-id 58 --query "voltage unbalance" --mode hybrid_rerank --rerank-limit 5 --protect 1
python -B -m unittest wind_kb_phase2.test_kb -v
python -B -m unittest discover -s tests -v
python -B evaluate_phase35.py --repeats 3
```

每次 evaluate_phase35.py 创建独立时间戳目录，生成各组 JSON、汇总、九个情景和全事件回归。上述 RESULTS.md 是这次运行的解读。analyze_phase3.py 和 make_review_set.py 是初次归档脚本，采用排他写入，已有产物时不必再次运行。复盘其他历史快照可调用 analyze(source, target) 并选用新目录。

## 调用顺序

1. src/context/context_builder.py 先用 Phase 1 工具读取一次真实模型证据。先看用户问题再决定是否追加测点。auto 只在综合复核时加入前三项特征和模型术语，避免以事件信息干扰单独的问题。检索词不包含事件标签及原融合判断。原始事件、审计间断、知识证据和校验状态分开保存。
2. src/retrieval/router.py 将原话分为编号、简单领域、跨语言、综合分析、历史案例、域外和证据不足。auto 优先 exact 查表，简单问题用 BM25，单物理量长问句可选 Dense，双语术语用 hybrid，综合题默认 hybrid_rerank。历史案例缺少事件边界则不查。域外直接停止召回。缺手册等问题先用低成本检索，再校验证据种类。--no-auto-rerank 关闭自动重排。
3. src/retrieval/terms.py 用原始 feature_description.csv 中 238 条描述建立词典。原表缺失时退回 Phase 2 的解析表。以词界区分 active 和 reactive，保留电压、电流、相别、位置和通道限制。别名为人工维护，不能覆盖全部自然语言。向量库不因改写查询而重建。原问题、扩展输入和重排输入见 retrieval 下 original_query、rewritten_query、rerank_query。
4. src/retrieval/search.py 在推理前逐次过滤范围，项目案例限同场、不同事件、不同机组、早于事件起点及已审核快照。回顾时通用资料缺少可用时间可以使用。as_of 要求严格时间证明。审核清单或文件变更后应重启本地进程重新加载快照。历史 Word 仍隔离。
5. src/retrieval/hybrid_search.py 逐片段累计 w_bm25/(k+rank_bm25) 和 w_dense/(k+rank_dense)，缺席不计，同分按 chunk_id 排序。标准为 1 和 1，固定加权默认 1 和 1.5。动态权重对跨语言、综合和历史查询用 1 和 2，其余用 2 和 1。默认 k 为 60，每路取 20。protected_pool 在有限预算内保留每路前 N，再按融合顺序补满，原融合名次不变。交叉编码器独立决定最终顺序。auto 默认预算 10，手动 hybrid_rerank 不指定预算则全量。--protect 0 用于不保护对照。返回数量不超过实际重排池大小。
6. src/retrieval/inference_cache.py 的 InferenceCache 为进程内 4096 项 LRU。vector_search.py 的查询向量使用模型命名空间和完整查询。reranker.py 使用模型版本与配置、实际重排问题、标题和正文。只给未命中的查询文档对打分。排序、授权和事件证据不进缓存。进程退出即失效，命令行重复启动仍付出模型初始化成本。可调用 default_engine().cache.clear() 清理。文档向量继续使用原 SQLite。
7. src/retrieval/evidence_gate.py 核对本次允许集合、可用时间、机组、事件、相别、编号、问题领域和资料类型。无词项交集时要求向量余弦至少 0.55，这是未标定启发式。综合校验另查原 Fusion 关系和审计间断。knowledge_status 描述知识，model_status 保留原判断，status 描述本次复核，requires_human_review 可以因模型冲突而为真。单独查询物理量充分时仍可保留事件复核要求。空知识也保留真实模型证据。各类检索分数均不得用作设备故障概率。
8. 11 个 Python 工具使用原入口。三个检索工具增加 mode 和可选 trace 字典。显式策略继续返回未按相关性拒绝的基线列表，以便复现实验。授权和时间过滤始终生效。实际引用建议使用 auto，或逐条核对 evidence_gate.accepted_evidence。trace 中包含被淘汰候选，仅供调试。

## 人工审核和实验

- make_review_set.py 从已存在的测点与知识卡生成 138 条问题草稿，24 条精确编号、28 条自然语言、34 条跨语言、10 条同义表达、6 条综合、12 条易混淆、12 条域外及 12 条证据不足。110 条 draft_dev 和 28 条 draft_reserved。后者是按传感器对留出的草稿，仅覆盖部分类型。原 retrieval_test.json 继续独立封存。
- 在独立副本上审核。先隐藏 candidate_doc_ids、系统排序和分数，由两位审核者分别查阅允许的全库原文和适用限制。可增加漏标文档，不能只从推荐列表选择。对每个 doc_id 在 relevance_grade 中填 0 无关、1 有辅助价值、2 直接支持。将相关编号写入 reviewed_relevant_doc_ids。标清哪些问题只能靠事件工具回答，哪些应当拒答。无可用知识时允许空列表，必须在 reviewer_notes 中写明理由。
- 分歧交第三方复核，记录版本、审核人、日期、证据来源和最终规则。review_status 从 pending 改为 reviewed，再冻结副本。按 group_id 整组分配，人工复查跨组近义问题，正式测试前保证类型覆盖并去除与原划分的语义重复。新增保留题不要用来选权重或阈值。
- src/evaluation/retrieval.py 的 metrics_at_5 以首次出现的文档计算二元指标。evaluate_phase35.py 将原排名和过滤后可引用排名分开，记录空答、候选漏召回、耗时和缓存。当前只对原开发及四条既有待审题做探索。草稿、原测试和人工评分不进入调参。现有指标不能代替人工复核后的最终结果。

## 边界

旧实验仍存在窗口重叠和回顾式评估限制。当前规则可能误判领域、位置或资料充分性。没有经过审核的项目历史案例或厂家维修手册。当前实验顺序执行，CPU 负载、量化批次、输入长度和问题分布均可能影响结果。可以据此讨论下一阶段的受控原型，正式性能论证和现场自动化仍需独立验收。
