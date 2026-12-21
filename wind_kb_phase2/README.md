# 风电事件复核 · Phase 2 离线知识检索

这个包把历史事件的传感器特征与公开资料放在同一次查询中，方便复核异常信号。只使用 Python 标准库，已在 Python 3.12 下测试。运行时无需联网、API Key 或模型权重。程序不改动原项目的算法、数据和融合状态。

## 从项目根目录运行

将压缩包解压到含有 `src`、`outputs` 和 `demo_evidence.py` 的目录。确认能看到 `wind_kb_phase2/__main__.py`，避免多套一层同名文件夹。如果已有同名目录，请先比对差异，保留已有改动。

以下命令使用已经可运行的 Python 解释器。若旧虚拟环境因电脑迁移失效，可继续使用上次通过测试的 Python 3.12 解释器，通过其绝对路径启动。

先执行不依赖毕业设计文件的测试与检索。

```powershell
python -X utf8 -m unittest wind_kb_phase2.test_kb -v
python -X utf8 -m wind_kb_phase2 --query "sensor_140_std 的重构误差最高，能确认三相电压不平衡吗？" --top-k 3
```

再接入已有的 Phase 1 项目。下面第一行运行原项目测试，后面的命令验证真实事件读取。完整事件检查只读取指定融合清单中的事件编号及工具公开输出。

```powershell
python -X utf8 -m unittest discover -s tests -v
python -X utf8 -m wind_kb_phase2 --event-id 58 --query "能确认三相电压不平衡吗？"
python -X utf8 -m wind_kb_phase2 --event-id 49
python -X utf8 -m wind_kb_phase2 --event-id 55
python -X utf8 -m wind_kb_phase2.check_project
```

- 若要使用其他版本的融合清单，可在最后一条命令后加 `--index "实际的融合清单路径"`。先核对 Phase 1 使用的是否为相同版本。
- 如需输出结构化结果，在检索命令末尾加 `--json`。可通过 `--include-cases` 显式加入两个外部案例。
- 查询示例为 `python -X utf8 -m wind_kb_phase2 --query "齿轮油入口压力降低" --include-cases`。
- 该目录可以独立移除。归档时保留资料来源，避免把本地实验快照、密钥、虚拟环境或缓存一同提交。

## 代码阅读顺序

1. `__main__.py` 的 `run` 组织一次请求，分别返回原始事件摘要和检索到的参考资料。
2. `bridge.py` 的 `event_summary` 调用已有 `src.tools.get_event_evidence`，只提取事件号、原融合状态和前三个测点。接口按前一阶段报告编写，真实字段需要在本地联调。
3. `make_query` 使用问题、特征名及测点描述组装查询，不把系统的原判断加入检索词。没有测点也没有提问时保持空结果。
4. `retrieval.py` 加载 `data/cards.jsonl`。其中每行是一段独立知识。中文按连续双字切分，英文和特征编号保留原词，另拆出 avg、std 等统计后缀。
5. `KnowledgeIndex.search` 用 BM25 检索标题、关键词和资料概述。返回出处、定位章节、原理解读、匹配词与分数。评分参考 [Lucene BM25Similarity](https://lucene.apache.org/core/9_12_3/core/org/apache/lucene/search/similarities/BM25Similarity.html) 的 IDF 和参数约定，为独立实现，分值只用于本次查询内部排序。
6. `check_project.py` 做全量接口检查。使用 `test_kb.py` 中的合成样例可验证逻辑，但真实事件数需要以本机检查为准。

也可以直接调用 Python 接口。

```python
from wind_kb_phase2.retrieval import KnowledgeIndex
index = KnowledgeIndex()
for hit in index.search("RMS 电压的标准差", top_k=3):
    print(hit["doc_id"], hit["title"], hit["section"], hit["source_url"])
```

## 资料与边界

16 条中文资料来自 6 个公开来源。14 条通用知识默认启用，另有 2 条文献案例。每条的 `text` 是中文概述，`interpretation` 是对本项目适用范围的解读。完整出处见各行的 `source`、`source_url` 和 `section`。未核对具体版本年份的条目将 `publication_year` 保留为空。知识卡没有收录项目的事件标签、事后诊断、现场维修工单或厂商专用操作规程。

- 当前仅支持事后复核。公开资料的发表时点可能晚于事件，匿名时序的日历时间也可能经过变换。请勿用这批材料证明历史在线预警能力。
- 空结果表示本次没有可用词项匹配。命中仅代表文本关联，不能直接确认部件故障或取代人工决策。开启外部案例后仍需核实其设备与工况是否适用。
- 对于已确认的预警区间之外的测点，遵循原项目的查询限制。缺少排名时不生成替代测点。字段映射或记录缺失时需要核对原接口。
- 这是 RAG 的检索阶段。尚未包含向量模型、生成模型、工具规划、实时数据截止校验或正式评测集。测试运行和命中数都不能替代独立标注后的 Recall@5 与 Precision@5。
