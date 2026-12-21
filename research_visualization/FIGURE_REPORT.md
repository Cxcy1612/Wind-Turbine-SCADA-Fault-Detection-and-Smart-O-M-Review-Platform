# 风电机组智能运维系统 · 科研图表解读

本图集依据 CARE 三场原始记录、C 场模型归档、检索评估及 20261220_205207_761349_offline_local 验收记录制作。图号后缀用于分开评价任务。综合展示建议按 01、05、06、07、08B、11、09、10、12 的顺序讲述。

## 统计边界

事件、滑动窗口、预警段、检索问题和软件检查使用不同分母。除图 19 的既有运行轨迹外，Agent 部分均采用存档离线验收。没有重新训练、覆盖预测或发送新请求。来源索引中的项目路径与交付文件夹内的相对路径分别以原项目和本图集为基准。

离线检测以正类为异常。F1 = 2TP / (2TP + FP + FN)，正常事件误报率 = FP / (FP + TN)。ROC 使用连续概率。PR 曲线以 AP 概括。图 06 的纵轴在 125 V 以上按对数显示，零值仍保留。图 18 为独立的补充回放，不修改任何已发布指标。

## 图 01　三个风场的数据规模与事件构成

[中文图](figures/ppt/Figure_01_dataset.png) · [论文 PDF](figures/paper/Figure_01_dataset.pdf) · [数据](source_data/Figure_01_dataset.csv)

逐个事件文件统计唯一机组、标签和原始数据行，跨场机组按风场分别计数。

**来源文件**　`research_visualization/source_data/raw_census.csv`、`data/raw/CARE_To_Compare/Wind Farm A/event_info.csv`、`data/raw/CARE_To_Compare/Wind Farm B/event_info.csv`、`data/raw/CARE_To_Compare/Wind Farm C/event_info.csv` 等 99 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　C 场含 58 个事件，约占全部记录的 60.8%。

**限制**　行数不是独立事件数，匿名时间不可直接跨场对齐。

**面试讲法**　先介绍三个风场，再指向绿色高亮的核心实验集。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 02　异常标注区间内的五路 SCADA 信号

[中文图](figures/ppt/Figure_02_signals.png) · [论文 PDF](figures/paper/Figure_02_signals.pdf) · [数据](source_data/Figure_02_signals.csv)

发电机冷却空气温度、转子转速、功率、电压、振动的原始十分钟采样。

**来源文件**　`data/raw/CARE_To_Compare/Wind Farm C/datasets/31.csv`、`data/raw/CARE_To_Compare/Wind Farm C/event_info.csv`、`data/raw/CARE_To_Compare/Wind Farm C/feature_description.csv`

**读图结论**　同一标注期内不同物理量的波动并不同步。

**限制**　保留匿名数据尺度，不由波形判断根因。

**面试讲法**　从橙色区间对比各通道的变化。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 02B　事件 36 缺少 144 个连续采样点

[中文图](figures/ppt/Figure_02b_gap.png) · [论文 PDF](figures/paper/Figure_02b_gap.pdf) · [数据](source_data/Figure_02b_gap.csv)

按十分钟时间索引核查缺失点，空值断线。

**来源文件**　`data/raw/CARE_To_Compare/Wind Farm C/datasets/36.csv`、`data/raw/CARE_To_Compare/Wind Farm C/feature_description.csv`

**读图结论**　缺口持续 24 小时，缺 144 条。

**限制**　数据缺失原因未知。

**面试讲法**　说明如何保留缺口并避免停机误判。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 03　转速、功率与工程特征之间的秩相关

[中文图](figures/ppt/Figure_03_correlation.png) · [论文 PDF](figures/paper/Figure_03_correlation.pdf) · [数据](source_data/Figure_03_correlation.csv)

八路信号和两个绘图时派生的工程特征，以 Spearman 秩相关和成对有效数表示。

**来源文件**　`data/raw/CARE_To_Compare/Wind Farm C/datasets/31.csv`、`data/raw/CARE_To_Compare/Wind Farm C/feature_description.csv`

**读图结论**　转子转速与有功功率的秩相关为 0.990。

**限制**　仅单事件全时段探索，派生量不代表既有模型输入。

**面试讲法**　用热图说明共线性与特征筛选思路。

**论文用途**　适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。

## 图 04A　传统分类器的事件级表现

[中文图](figures/ppt/Figure_04a_events.png) · [论文 PDF](figures/paper/Figure_04a_events.pdf) · [数据](source_data/Figure_04a_events.csv)

先按事件或窗口、折号核对样本，再用原始二分类预测与概率重算指标。

**来源文件**　`outputs/offline_detection/event_level_ml_vote_final/ml_event_predictions_all_models.csv`

**读图结论**　Shallow tree 的汇总 F1 最高，为 0.667。

**限制**　均为折外重复投票，不代表跨场泛化。

**面试讲法**　先说明样本单位，再比较召回与误报。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 04B　深度学习模型的窗口分类表现

[中文图](figures/ppt/Figure_04b_windows.png) · [论文 PDF](figures/paper/Figure_04b_windows.pdf) · [数据](source_data/Figure_04b_windows.csv)

先按事件或窗口、折号核对样本，再用原始二分类预测与概率重算指标。

**来源文件**　`outputs/window_supervised_offline_detection/farmC_1dcnn_window_improved/all_window_predictions.csv`、`outputs/window_supervised_offline_detection/farmC_cnn_gru_window_final/all_window_predictions.csv`、`outputs/window_supervised_offline_detection/farmC_tcn_window_final/all_window_predictions.csv`

**读图结论**　CNN–GRU 的汇总 F1 最高，为 0.160。

**限制**　窗口有重叠，不能与事件级指标直接排名。AP 使用阶梯积分。

**面试讲法**　先说明样本单位，再比较召回与误报。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 04C　卷积与图自编码器的提前预警表现

[中文图](figures/ppt/Figure_04c_autoencoders.png) · [论文 PDF](figures/paper/Figure_04c_autoencoders.pdf) · [数据](source_data/Figure_04c_autoencoders.csv)

比对三份逐事件标签和编号后，按相同预警字段汇总。

**来源文件**　`outputs/predict_detection/all_turbines_autoencoders_improved/all_turbines_event_results.csv`、`outputs/predict_detection/correlation_graph_autoencoder/all_turbines_event_results.csv`、`outputs/predict_detection/mutual_information_graph_autoencoder/all_turbines_event_results.csv`

**读图结论**　ConvAE 的 30 天召回 70.4%，两种图模型分别为 40.7%、48.1%。

**限制**　阈值与特征选择不同。正常期误报不等于窗口前预警占比。

**面试讲法**　区分互信息、秩相关构图及各自代价。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 04D　同一套流式告警，三种匹配口径

[中文图](figures/ppt/Figure_04d_streaming.png) · [论文 PDF](figures/paper/Figure_04d_streaming.pdf) · [数据](source_data/Figure_04d_streaming.csv)

按 V5 存档的 any_overlap、meaningful 和 operational 三组事件评价指标。

**来源文件**　`outputs/streaming_detection/farmC_general_multidetector_v5_evaluation/overall_streaming_metrics.json`

**读图结论**　有效口径召回 85.2%，运行口径召回 37.0%，误报也下降。

**限制**　这是同一告警系统的不同匹配定义，不能当作三次训练。

**面试讲法**　比较误报与漏检之间的取舍。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 05　浅层决策树投票提高 F1，同时减少正常事件误报

[中文图](figures/ppt/Figure_05_optimization.png) · [论文 PDF](figures/paper/Figure_05_optimization.pdf) · [数据](source_data/Figure_05_optimization.csv)

从保存的 TP、FP、FN、TN 重算 F1 与正常事件误报率。

**来源文件**　`outputs/offline_detection/event_level_ml_vote_final/ml_selected_model_metrics.json`

**读图结论**　F1 提升 0.148，误报率下降 19.35 个百分点。

**限制**　规则基线使用原始汇总，模型为重复嵌套交叉验证投票。

**面试讲法**　分别解释 F1 的绝对变化和误报率的百分点变化。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 06　ConvAE 在事件参考时刻前 11.38 天首次预警

[中文图](figures/ppt/Figure_06_warning_case.png) · [论文 PDF](figures/paper/Figure_06_warning_case.pdf) · [数据](source_data/Figure_06_warning_case.csv)

高压侧一相电压标准差、原始与平滑误差、模型阈值以及确认的预警段。

**来源文件**　`data/raw/CARE_To_Compare/Wind Farm C/datasets/70.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/all_turbines_event_results.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_70_anomaly/window_scores.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_70_anomaly/warning_episodes.csv` 等 5 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　预警起于 2022-10-29 04:50:00，比标注起点早 11.3819 天，覆盖 16 个窗口。

**限制**　横轴负数表示回看。预警出现在验证结束后，关联不能证明根因。

**面试讲法**　先沿红线读参考时间，再顺箭头回溯预警，并解释原始信号仅是线索。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 07　30 天内，27 个异常事件中有 19 个得到预警

[中文图](figures/ppt/Figure_07_warning_recall.png) · [论文 PDF](figures/paper/Figure_07_warning_recall.pdf) · [数据](source_data/Figure_07_warning_recall.csv)

按异常事件统计预警段起点是否落入 7、14、30 天回看期，直方图只计有预警者。

**来源文件**　`outputs/predict_detection/all_turbines_autoencoders_improved/all_turbines_event_results.csv`

**读图结论**　各期命中 [7, 13, 19]，30 天召回 70.4%，中位提前量 16.26 天。

**限制**　回看区间并非独立样本，长回看与校准期存在重叠风险。

**面试讲法**　先说明分母，再解释未命中事件没有提前量。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 08A　58 个历史事件的多模型证据矩阵

[中文图](figures/ppt/Figure_08a_evidence.png) · [论文 PDF](figures/paper/Figure_08a_evidence.pdf) · [数据](source_data/Figure_08a_evidence.csv)

按事件编号对齐离线、流式、提前预警、冲突和融合状态，并与 paired.json 逐条核对。

**来源文件**　`outputs/explanation/three_source_explanation_fusion/integrated_logged_event_evidence.csv`、`reports/agent_acceptance/20261220_205207_761349_offline_local/paired.json`、`reports/agent_acceptance/20261220_205207_761349_offline_local/result.json`

**读图结论**　27 个冲突案例中，27 个要求复核。

**限制**　不同模型的观察期和检出定义不同，未检出不等于健康。

**面试讲法**　从事件 58 一行说明为何保留分歧。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 08B　融合结果中有 40 个事件需要人工复核

[中文图](figures/ppt/Figure_08b_fusion.png) · [论文 PDF](figures/paper/Figure_08b_fusion.pdf) · [数据](source_data/Figure_08b_fusion.csv)

分别统计最终状态和两个重叠标记。

**来源文件**　`outputs/explanation/three_source_explanation_fusion/integrated_logged_event_evidence.csv`、`reports/agent_acceptance/20261220_205207_761349_offline_local/paired.json`、`reports/agent_acceptance/20261220_205207_761349_offline_local/result.json`

**读图结论**　需复核、异常、正常分别为 [40, 17, 1]，冲突 27，提前预警 36。

**限制**　模型决策不是故障真值。

**面试讲法**　不要把冲突和预警当作额外事件数。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 09　加权融合配合查询扩展，候选召回率最高

[中文图](figures/ppt/Figure_09_retrieval.png) · [论文 PDF](figures/paper/Figure_09_retrieval.pdf) · [数据](source_data/Figure_09_retrieval.csv)

同一批 7 个带候选的问题，比较原始 Top 5，另 3 个无关问题不计入排序分数。

**来源文件**　`reports/phase35/20261219_214324_643877/summary.json`、`reports/phase35/20261219_214324_643877/A.json`、`reports/phase35/20261219_214324_643877/B.json`、`reports/phase35/20261219_214324_643877/C.json` 等 8 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　BM25 召回 81.0%，加权加扩展为 95.2%，精确率 31.4%，NDCG 0.953。

**限制**　候选相关文档未经独立审核，开发与探测问题仅用于探索。

**面试讲法**　先比较 C 与 E，再说明 E+ 的额外变化来自扩展。

**论文用途**　适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。

## 图 10　动态路由将平均检索耗时从 1015 ms 降至 106 ms

[中文图](figures/ppt/Figure_10_latency.png) · [论文 PDF](figures/paper/Figure_10_latency.pdf) · [数据](source_data/Figure_10_latency.csv)

横轴为每组预热后 30 次未命中缓存检索的均值，纵轴为有候选问题的召回。

**来源文件**　`reports/phase35/20261219_214324_643877/summary.json`、`reports/phase35/20261219_214324_643877/A.json`、`reports/phase35/20261219_214324_643877/B.json`、`reports/phase35/20261219_214324_643877/C.json` 等 8 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　全量重排 1015.37 ms，动态路由 105.54 ms，两者样本召回均为 88.1%。

**限制**　包含 3 个无关问题的耗时，不能当作冷启动、完整 Agent 时延或生产 SLA。

**面试讲法**　把速度对比与最高召回的方案分开讲。

**论文用途**　适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。

## 图 11　事件 58 为什么需要人工复核？

[中文图](figures/ppt/Figure_11_agent_case.png) · [论文 PDF](figures/paper/Figure_11_agent_case.pdf) · [数据](source_data/Figure_11_agent_case.csv)

原始二相电压标准差、三条归档证据与同一事件 structured 选择记录。

**来源文件**　`outputs/explanation/three_source_explanation_fusion/integrated_logged_event_evidence.csv`、`data/raw/CARE_To_Compare/Wind Farm C/datasets/58.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_58_normal/warning_episodes.csv`、`reports/agent_acceptance/20261220_205207_761349_offline_local/paired.json` 等 5 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　离线平均概率 19.38%，相关告警 0 个，提前 8.1736 天，Fusion 要求复核。

**限制**　原始标签为正常。Fusion 记首末跨度 6 小时，预警文件按 7 个小时窗口计数。Mock 不是在线诊断。

**面试讲法**　按时间尺度解释冲突，再指出 Agent 选取的知识与证据编号。

**论文用途**　适合论文的系统验收或案例分析部分，不用作检测准确率证据。

## 图 12　离线验收与知识选项覆盖

[中文图](figures/ppt/Figure_12_acceptance.png) · [论文 PDF](figures/paper/Figure_12_acceptance.pdf) · [数据](source_data/Figure_12_acceptance.csv)

测试总数来自两套测试。事件回归按首次通过数，融合按两种模式累计，联调要求路由、来源和融合同时通过。

**来源文件**　`reports/agent_acceptance/20261220_205207_761349_offline_local/result.json`、`reports/agent_acceptance/20261220_205207_761349_offline_local/paired.json`、`reports/agent_acceptance/20261220_205207_761349_offline_local/DEVELOPMENT.md`、`reports/agent_acceptance/20261220_205207_761349_offline_local/RESULTS.md`

**读图结论**　自动化 297 项通过，按编号或标题核验 254 条。相同正文探测的选项覆盖从 14/253 提高到 253/253。

**限制**　不同检验分母不能相加，未评价真实 DeepSeek 成功率。

**面试讲法**　解释 Gate 仍会拒绝不适用资料，编号往返与来源校验如何配合。

**论文用途**　适合论文的系统验收或案例分析部分，不用作检测准确率证据。

## 图 13　窗口分类的 ROC 与精确率–召回率曲线

[中文图](figures/ppt/Figure_13_roc_pr.png) · [论文 PDF](figures/paper/Figure_13_roc_pr.pdf) · [数据](source_data/Figure_13_roc_pr.csv)

由 3 个模型相同的窗口标签与概率重算 ROC 和 PR。

**来源文件**　`outputs/window_supervised_offline_detection/farmC_1dcnn_window_improved/all_window_predictions.csv`、`outputs/window_supervised_offline_detection/farmC_cnn_gru_window_final/all_window_predictions.csv`、`outputs/window_supervised_offline_detection/farmC_tcn_window_final/all_window_predictions.csv`

**读图结论**　正例占比 1.98%，最高 AP 为 0.066。

**限制**　低基率下较高 ROC-AUC 不保证高精确率。

**面试讲法**　结合右图说明类别不平衡对误报的影响。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 14　误报和漏检分别减少了多少？

[中文图](figures/ppt/Figure_14_confusion.png) · [论文 PDF](figures/paper/Figure_14_confusion.pdf) · [数据](source_data/Figure_14_confusion.csv)

同一事件分类任务的两个混淆矩阵。

**来源文件**　`outputs/offline_detection/event_level_ml_vote_final/ml_selected_model_metrics.json`

**读图结论**　误报 13 → 7，漏检 13 → 10。

**限制**　二分类只表示模型输出，不能替代人工复核。

**面试讲法**　从两个浅橙色格子解释误报和漏检成本。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 15　三个窗口模型的训练与验证损失

[中文图](figures/ppt/Figure_15_learning.png) · [论文 PDF](figures/paper/Figure_15_learning.pdf) · [数据](source_data/Figure_15_learning.csv)

按模型读取第一折训练日志的 loss 和 val_loss。

**来源文件**　`outputs/window_supervised_offline_detection/farmC_1dcnn_window_improved/fold_01/training_history.csv`、`outputs/window_supervised_offline_detection/farmC_cnn_gru_window_final/fold_01/training_history.csv`、`outputs/window_supervised_offline_detection/farmC_tcn_window_final/fold_01/training_history.csv`

**读图结论**　各折保存的实际训练轮次为 1D CNN 12, CNN–GRU 19, TCN 17。

**限制**　单折曲线只反映训练过程，不据此判断泛化。

**面试讲法**　展示学习轨迹和验证曲线波动，随后转到图 04B。

**论文用途**　适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。

## 图 16　哪些特征影响了浅层树的分类？

[中文图](figures/ppt/Figure_16_importance.png) · [论文 PDF](figures/paper/Figure_16_importance.pdf) · [数据](source_data/Figure_16_importance.csv)

按保存的决策树重要性排序，图中简化了五个字段名。

**来源文件**　`outputs/offline_detection/event_level_ml_vote_final/ml_feature_importance.csv`

**读图结论**　首项 rejected_localized_detector_score_max 占 44.5%。

**限制**　相关特征可能分摊重要性，权重不表示故障概率。

**面试讲法**　说明局部检测统计量如何进入事件分类。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 17　按各自阈值归一化的重构误差分布

[中文图](figures/ppt/Figure_17_error_distribution.png) · [论文 PDF](figures/paper/Figure_17_error_distribution.pdf) · [数据](source_data/Figure_17_error_distribution.csv)

每个窗口按所属事件组归一化频率，横轴为原始 score_ratio。

**来源文件**　`outputs/predict_detection/all_turbines_autoencoders_improved/all_turbines_event_results.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_55_anomaly/window_scores.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_81_anomaly/window_scores.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_47_anomaly/window_scores.csv` 等 59 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　两个事件组的误差分布重叠，仅超阈值不足以确认故障。

**限制**　重叠窗口有依赖，按组展示不能解释为独立概率。

**面试讲法**　先说明阈值归一化，再解释局部和持续性筛选。

**论文用途**　适合放入论文，保留图注中的时间范围、样本单位和评估条件。

## 图 18　改变预警门槛，召回和误报如何变化？

[中文图](figures/ppt/Figure_18_thresholds.png) · [论文 PDF](figures/paper/Figure_18_thresholds.pdf) · [数据](source_data/Figure_18_thresholds.csv)

以每个事件保存的候选阈值回放。先逐窗比对原 confirmed_warning，再按同分位数分别统计异常前召回与正常区间误报。

**来源文件**　`outputs/predict_detection/all_turbines_autoencoders_improved/all_turbines_event_results.csv`、`scripts/autoencoder_early_warning/train_all_turbines_independent_conv_autoencoders_improved.py`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_55_anomaly/window_scores.csv`、`outputs/predict_detection/all_turbines_autoencoders_improved/event_55_anomaly/threshold_calibration_candidates.csv` 等 118 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　召回范围 18.5% 至 74.1%，误报范围 19.4% 至 41.9%。

**限制**　新增的敏感性分析，回看与验证期可能重叠，不能用于测试集选参。

**面试讲法**　解释为什么不能只追求高召回。

**论文用途**　适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。

## 图 19　一次历史调用如何触发报告降级

[中文图](figures/ppt/Figure_19_agent_trace.png) · [论文 PDF](figures/paper/Figure_19_agent_trace.pdf) · [数据](source_data/Figure_19_agent_trace.csv)

仅抽取历史节点名、顺序、工具名、耗时与拒绝代码。CSV 保留完整节点序列。

**来源文件**　`.agent_logs/3b9701c762cc41eebda7a409e454732b.jsonl`、`reports/agent_acceptance/20261220_205207_761349_offline_local/replay.json`、`reports/agent_acceptance/20261220_205207_761349_offline_local/DEVELOPMENT.md`

**读图结论**　两次工具成功，报告在第 17 和 19 步校验失败，转入本地报告。

**限制**　只代表一次历史真实调用，原始声明不可恢复。

**面试讲法**　用红色节点区分工具成功、报告失败和规则兜底。

**论文用途**　适合论文的系统验收或案例分析部分，不用作检测准确率证据。

## 图 20　哪些问题最容易漏掉候选文档？

[中文图](figures/ppt/Figure_20_query_gaps.png) · [论文 PDF](figures/paper/Figure_20_query_gaps.pdf) · [数据](source_data/Figure_20_query_gaps.csv)

逐题用返回文档与候选集合的交集计算 Recall@5。CSV 保留问题、候选、遗漏文档与原始排名。

**来源文件**　`reports/phase35/20261219_214324_643877/summary.json`、`reports/phase35/20261219_214324_643877/A.json`、`reports/phase35/20261219_214324_643877/B.json`、`reports/phase35/20261219_214324_643877/C.json` 等 8 个文件，完整逐文件路径见 FIGURE_DATA_SOURCES.csv。

**读图结论**　平均覆盖较低的问题为 dev1，可优先复核该问题的候选集。

**限制**　不同题目候选数少，单个文档变动会显著影响比率。

**面试讲法**　选取浅色格说明失败分析，并回到 CSV 核查。

**论文用途**　适合作为探索性分析或附录。正式性能结论需独立审核与留出评测。

## 暂缺的实验与阅读建议

未找到以相同目标、相同标签和一致留场方案训练并在 A、B、C 分别测试的逐样本预测，因此未绘制跨场泛化排名。需要补充留一风场验证、统一传感器映射和各场独立测试预测。三场数据规模图不可替代泛化实验。

检索实验还缺少独立审核后的相关性标注。知识选择覆盖、软件验收和一次历史运行均不能估算真实 API 成功率。ConvAE 长回看需补充严格分离训练、校准、回看期的前瞻评估。
