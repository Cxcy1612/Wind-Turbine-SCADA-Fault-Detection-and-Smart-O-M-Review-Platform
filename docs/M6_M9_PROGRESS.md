# M6–M9 续作记录
2026-12-31 本机 main，已有改动保留，未提交。接手时不存在进度文件、WIND_SCADA_M6.md 和 WIND_SCADA_M6_EVAL.json。上次实验证据 reports/scada/20261230_203006_616304_m5，95 文件 36 台。依据总任务书 §§8–9、验收 JSON 及用户附件执行。
- M6 待实现。复用 M2 SQLite 调度、SSE、LangGraph、M1/M3/M4/M5 计算，七技能和导出。
- M7 待实现。审批中断、恢复、幂等与本地工单。
- M8 待实现。历史功率、虚拟测点及独立留机实验。先检查本机依赖。
- M9 待实现。统一编排、记忆、追踪、三架构规则与 Mock 评测。真实 API 不执行。
- 待统一运行旧测试及浏览器。恢复命令 powershell -ExecutionPolicy Bypass -File .\run_review_web.ps1 -Action Build 和 -Action Start。

M6 计算与导出已接入 orchestrator.py、skills/*.json、review_report.py、jobs.py、worker.py、evidence_gate.py。C-1 跑通多路分析，温差 6 对，RAG 命中 ae.error#0001。M7 storage.py / hitl.py 新增审批事务与可恢复中断。API、前端和联合验证待完成。旧 venv 解释器已失效，M8 正在安装隔离依赖。

M6/M7 API 已接入 src/review_web/operations.py、app.py、jobs_api.py，M9 适配器 review_model.py。修复计划排序后真实 C 场 58 文件全部完成，见 reports/scada/20261231_011523_084505_review（380 段、394 有效、12 不足），PDF 首页已渲染。M7 中断序列化与恢复单测通过，待权限并发。M8 隔离安装 .scada_cache/ml8，脚本 scada_tests/m8.py --pilot，正式去掉 --pilot；按文件目录 done.json 恢复。

M7 中断恢复测试通过。M8 完成 C-1 先导和 C-1/4/5/6/8/9 六文件 CPU 实验，.scada_cache/m8/results.json，392 行指标。M9 初测误将每次实际 us 耗时计入业务摘要，单独保留计时后复测。待前端和回归。

Vue Operations.vue、operations.css 及工作台入口已构建，scada_tests/m69_browser.py + frontend/tests/m69.cjs 使用临时后端和 Edge 跑通桌面、390px、三种导出和审批归档，见 20261231_012551_326399_m69web。scada_tests/test_review_ops.py 和旧版回归执行中。已有 M8 结果请勿重训。

M6-01 已在 20261231_013133_559387_review 复算 58 份、22 台、380 段，849 行口径相同。M6-02…05、M7-01…03、工具超时、隔离与摘要篡改等 7 项专项通过。修复移动端导航重叠和退回补充签审版本校验，新旧 Edge 复验中。M8 使用 python -B -m scada_tests.m8_replay 只加载冻结权重，20261231_013329_172668_m8verify 中 15543 个输出、392 组指标复验一致。旧 Agent 297 项、58×2 案例及 18 项检索回归通过。

## M6–M9　本地历史复核与模型实验 · 2026-12-31

[智能复核](http://127.0.0.1:8765/?mode=review) · [实验中心](http://127.0.0.1:8765/?mode=models) · [交付报告](../reports/scada/20261231_M6_M9_delivery/RESULTS.md) · [复现命令](../reports/scada/20261231_M6_M9_delivery/RUN.md) · [验收明细](../reports/scada/20261231_M6_M9_delivery/ACCEPTANCE.md)

在项目根目录执行 `powershell.exe -ExecutionPolicy Bypass -File .\run_m6_m9.ps1 -Action Start`。保持本地规则与 Skills 默认，复核报告只读历史数据，工单仅经人工确认后写入本机 SQLite。历史盲预测仍为独立会话。使用 Replay 读取冻结 M8 权重，不需要重复训练。

**最新状态优先于上文中间记录**　M6-01…05 与 M7-01…03 pass；M8 六份时间留出和一次留机 pass，跨场量纲 blocked，全量深度训练 not_run；M9 离线 pass，真实 API not_run。旧 416 项与新增 7 项均通过。Edge 宽窄屏、旧 M0/M1 16 项、M2 6 项和 M3–M5 交互均已复验。修复导航挤压、归档路径、退回后版本及中文 PDF 换行。49 页最终 PDF 见统一目录，使用相同冻结证据再导出。未修改旧实验，未提交。后续只需复用 [变更清单](../reports/scada/20261231_M6_M9_delivery/FILES.md) 和 [架构图](../reports/scada/20261231_M6_M9_delivery/ARCHITECTURE.md)，未安排自动训练或真实调用。
