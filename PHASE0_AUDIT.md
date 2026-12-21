# Wind Farm C 数据审计与证据层验收

审计日期为 2026-12-19。范围为当前工作区已保存的 Logged Events 实验快照。只读查询，无训练、模型反序列化、联网或 API 调用。本文是本次快照的记录，后续重跑审计只向终端打印新结果。

## 1. 环境与复现

在 wind_farm_fault_detection 项目根目录，用 Python 3.10 及以上版本执行以下命令。本次实际使用 Python 3.12.16。

```powershell
python audit_evidence.py
python demo_evidence.py --event-id 58
python -m unittest discover -s tests -v
```

本机当前终端没有全局 python 和 git 命令。外层 venv/pyvenv.cfg 仍指向旧电脑 Lenovo 用户的 Python 3.13.12，启动失败。本次采用 Codex 随附的解释器和 Git。可在本机 PowerShell 会话临时加入解释器目录，关闭终端即失效。

```powershell
$runtime = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python'
$env:Path = "$runtime;$env:Path"
```

该解释器已安装 pandas 3.0.1、numpy 2.3.5。requirements.txt 所列 scikit-learn、matplotlib、joblib 未安装，科研脚本还使用未列入该文件的 TensorFlow 和 OpenAI SDK，本解释器也未安装。新增代码只使用标准库。data/raw 中有 0 个文件，无法验证原始 SCADA 或重跑训练。内层仓库初始干净，外层起初已标记 wind_farm_fault_detection 修改，未改变索引或提交。

## 2. 文件与关联关系

fusion_manifest.json 的 7 个输入均为旧电脑 C 盘绝对路径，原位置均不可用。现有工作区在 F 盘。保留历史清单，用代码文件位置确定项目根目录。清单中 7 项的本地对应文件为下表中的 V2 两项、V5 两项、ConvAE 目录、事件表和字典。工具按需读取，其中 V2 解释表没有作为自由文本输入透传。

| 数据源 | 项目相对位置 | 用途 |
|---|---|---|
| Offline V2 | outputs/offline_detection/event_level_ml_vote_final/ml_event_predictions.csv | 58 条外折投票结果，另有同目录 ml_event_explanations.csv。未用最终拟合训练预测或 V3 |
| Streaming V5 | outputs/streaming_detection/farmC_general_multidetector_v5_evaluation/event_level_streaming_evaluation.csv | 58 个窗口，核对风场、时间、检测标志和整份回放片段数 |
| V5 告警 | outputs/streaming_detection/farmC_general_multidetector_v5_all/all_stream_detected_episodes.csv | 4,346 段。按 source_id、风场、机组匹配，再取分析窗口及前后各 24 小时内有关联的 246 段 |
| ConvAE | outputs/predict_detection/all_turbines_autoencoders_improved/ | all_turbines_event_results.csv 有 58 行，parsed_feature_description.csv 有 238 个基础信号。按事件查找预警、入选特征和重构误差表 |
| 融合 | outputs/explanation/three_source_explanation_fusion/ | integrated_logged_event_evidence.csv 提供窗口、最终状态和原因。fusion_manifest.json 提供缓冲和回看长度 |
| 历史上下文 | 同一融合目录的 logged_event_llm_payloads.jsonl | 独立审计 58 条，不将整条历史上下文返给 Agent |

四张事件表与 Logged Payload 的规范化事件编号集合一致。拒绝重复编号，未使用行序或最近时间猜测关联。已核对 Payload 的风场、窗口、离线状态、关联告警数、提前预警标志、融合状态及证据关系。所有事件均通过，融合结果为 40 个 review_required、17 个 anomaly、1 个 normal。这些是保存的判断，不能当作真实标签或模型准确率。

## 3. 实验协议与泄漏风险

- 在 ConvAE improved 脚本中，历史数据截断天数随真实类别变化。事件表中 31 条排除 1 天，27 条排除 14 天。对每行取数据起点与事件前 30 天的较晚者作为回看起点，再与验证期求交集。58/58 有正时长交集，训练终点晚于回看起点的为 0/58。时间范围交集不能证明每个窗口完全重复。验证校准与预警评估不独立，原指标不宜解释为严格在线泛化能力。
- 当前仅做事后分析。完整事件、后置 24 小时缓冲和历史交叉验证结果都可能使用查询时间之后的信息。没有实现实时 as-of 过滤。未来实验应固定与标签无关的切分，在回看开始前完成训练与阈值校准。
- 原始 CSV 含标签、正确性、事件描述和旧绝对路径。目录后缀也编码标签。工具按白名单构造返回值，来源使用 event_编号_*/文件名，验证唯一匹配。切分参数及事后诊断不得进入工具输出。内部 Repository 的原始索引只用于读取和审计，后续仅注册 src.tools 的八个公开函数。
- 递归检查 58 条 Payload 及 58 份工具输出的禁止字段、路径、目录后缀。用两份事件表中去重的 26 条非空事后描述检查完整文本复制，未发现匹配。该检查无法排除改写、间接提示或训练协议带来的信息。Off-log 与已生成解释不属于本次 Logged 验收范围。
- 历史 Payload 中 58 条 main_signal_evidence 均为空。新增传感器证据按预警区间选取 window_end，包含两端且严格早于事件开始，按特征平均重构误差排序，默认前 5。36 个有预警的事件返回排名，其余 22 个空列表。单位属于原信号，重构误差没有赋予物理单位。排名不代表根因，不影响融合决策。

## 4. 验收与调用

14 项 unittest 全部通过，包含全量公开接口、原决策及解释逐行一致性、跨目录 CLI、非法编号、重复编号、缺文件、坏表头、缺字段、非有限值、来源不一致、敏感字段注入和三个典型事件。测试依赖本地被 Git 忽略的 outputs 快照。仅复制源码不能执行完整验收。

| 事件 | 离线状态 | 关联告警 | 事件前预警 | 已有融合判断 |
|---|---|---:|---|---|
| 58 | normal | 0 | 提前约 8.17 天 | review_required |
| 49 | normal | 0 | 无 | normal |
| 55 | anomaly | 9 | 无 | anomaly |

Event 58 整份回放共有 122 段，窗口及缓冲内为 0。预警期从 2015-10-08 04:30 到 10:30，经过 6 小时，含 7 个小时级窗口。sensor_140_std 平均误差约 4.94387。保留原始融合判断和英文解释。Event 49 的历史判断需要独立复核，工具不使用真实答案修正它。

```python
from src.tools import get_event_evidence, get_sensor_description

result = get_event_evidence(58)
if "error" in result:
    print(result["error"])
else:
    for row in result["sensor_evidence"]["top_sensors"]:
        print(get_sensor_description(row["feature"]))
```

错误返回 error.code 和 error.field，CLI 出错退出码为 1。没有预警时，最早提前天数为 null，传感器列表为空。证据缺失或冲突时返回错误，禁止用默认正常结论填充。后续知识检索需按事件、机组和可用时间隔离案例，并独立保存引用，不更改 fusion_result。
