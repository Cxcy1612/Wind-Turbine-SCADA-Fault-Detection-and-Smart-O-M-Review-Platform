This part is the code part for the 'AI_Based-Fault-Detection-and-LLM-Assisted-Monitoring-for-Wind-Turbine-SCADA-Data' project.

## Wind turbine SCADA analysis

This repository covers offline detection, streaming alerts, ConvAE early warning, evidence fusion, retrieval, and an Agent for retrospective event review.

- [Research figures](research_visualization/CONTACT_SHEET_EN.png) · [中文图集](research_visualization/CONTACT_SHEET.png) · [逐图解读](research_visualization/FIGURE_REPORT.md)
- [SCADA 运行复核台与任务中心 · 本机安装与操作](REVIEW_WEB.md) · [M0 至 M5 阶段记录与验收](docs/scada_progress.md)
- [M5 机组对标](http://127.0.0.1:8765/?mode=profiles) · [虚拟传感器实验](http://127.0.0.1:8765/?mode=virtual) · [使用与复算](docs/m5.md) · [本地实验报告](reports/scada/20261230_203006_616304_m5/M5验收报告.html)。比较同场各文件的归一功率分布，验证独立温度测点的四种人工遮挡。原始读数和估计分离。
- [M4 相似历史检索](http://127.0.0.1:8765/?mode=similarity) · [圈选、后续走势与时序 RAG](REVIEW_WEB.md#similarity) · [架构图](docs/m4_architecture.svg) · [工具调用时序图](docs/m4_sequence.svg) · [本机 M4 实验结果](reports/scada/20261230_164658_973192_m4/M4验收报告.html)。选定 6 或 24 小时功率曲线，通过统计特征召回与受限 DTW 重排，核对同一文件内更早且续段已经结束的片段。可用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Similarity` 在本地复验。
- [M3 历史盲回放](http://127.0.0.1:8765/?mode=blind) · [独立批量回测](http://127.0.0.1:8765/?mode=evaluation) · [启动与复算](REVIEW_WEB.md#forecast) · [本机图表与逐点证据](reports/scada/20261230_160347_126675_m3/M3验收报告.html)。在 C 场 53 号机组 1.csv 选择评估起点，冻结 10、30、60 分钟的预测，再揭晓实际功率。95 份本地历史文件中，分机组汇总后，持久性的 MAE 在三个时距都更低。Ridge 在 10 分钟有 35 台、30 和 60 分钟各有 36 台的 RMSE 更低。
- [M2.4 工具执行详情、补检与取消](REVIEW_WEB.md#govern) · [本机验收报告与截图](reports/scada/20261230_152310_258733_governance/M2.4验收报告.html) · [治理对照实测](reports/scada/20261230_152310_258733_governance/RESULTS.md)。在“历史检测”中选择事件 36，补检缺口前后功率并展开扳手。独立验收运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Govern`，全量平台回归使用 `-Action Stream`。实测报告和截图保存在本机。
- [M2.3 实时任务进度、断线补发与隔离验收](REVIEW_WEB.md#sse) · [本机任务中心入口](http://127.0.0.1:8765/)。运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Stream` 可在已有数据、存档和生产构建上复测。
- [Agent runbook](AGENT_RUNBOOK.md) · [Offline validation](reports/agent_acceptance/20261220_205207_761349_offline_local/RESULTS.md)
- [Knowledge base](PHASE2.md) · [Retrieval](PHASE35.md) · [Figure generation](research_visualization/README.md)

The public repository includes code, tests, knowledge cards, selected reports and rendered figures. Raw [CARE to Compare data](https://doi.org/10.5281/zenodo.10958775), weights, experiment outputs, trace logs and derived CSV files stay local. Event demos, integration tests and figure regeneration require the corresponding local artifacts. See the runbook for offline setup. Never commit credentials.

## M6–M9　本地历史复核与模型实验 · 2026-12-31

[智能复核](http://127.0.0.1:8765/?mode=review) · [实验中心](http://127.0.0.1:8765/?mode=models) · [交付报告](reports/scada/20261231_M6_M9_delivery/RESULTS.md) · [复现命令](reports/scada/20261231_M6_M9_delivery/RUN.md) · [验收明细](reports/scada/20261231_M6_M9_delivery/ACCEPTANCE.md)

在项目根目录执行 `powershell.exe -ExecutionPolicy Bypass -File .\run_m6_m9.ps1 -Action Start`。保持本地规则与 Skills 默认，复核报告只读历史数据，工单仅经人工确认后写入本机 SQLite。历史盲预测仍为独立会话。使用 Replay 读取冻结 M8 权重，不需要重复训练。

