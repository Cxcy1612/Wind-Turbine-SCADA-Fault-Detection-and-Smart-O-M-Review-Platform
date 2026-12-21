# 风电科研图集

从 CONTACT_SHEET.png 选图。figures/ppt 为中文 16:9 的 3840 × 2160 PNG，figures/paper 为英文 300 dpi PNG 和矢量 PDF、SVG。图表编号与 source_data 下的 CSV 对应。英文总览为 CONTACT_SHEET_EN.png。

* FIGURE_REPORT.md 给出逐图解读、局限与答辩建议。
* FIGURE_DATA_SOURCES.csv 每行关联一张图与一个原始输入文件，路径相对原项目。
* reports/quality.csv 记录每个输出文件的检查结果。source_data/raw_census.csv 保存按原文件计数的清单。
* 附件包含绘图数据，不含完整 SCADA、模型、凭据或完整对话。复算需要把本目录保留在原项目根目录内。不要将原始数据或含测点的 CSV 随意公开。

## 复算

在原项目根目录使用 Python 3.12 和 PowerShell。已安装绘图库时只需最后一行。优先使用项目 .viz_deps，其他环境可使用新建虚拟环境并安装本图集的依赖。中文字体使用 Microsoft YaHei，英文使用 Arial。

    python -m pip install -r research_visualization/requirements.txt
    python research_visualization/generate_all_figures.py

可选参数 --refresh 重新扫描原始 CSV 并刷新选列。原始数据规模较大。入口依脚本位置识别根目录，自动扫描风场、模型目录、窗口和事件文件。版本固定到本次使用的真实实验和离线验收批次，防止混入其他任务。若当前数据文件缺失，请先核对映射清单。脚本会更新本图集自己的输出，不写实验目录。

## 使用说明

图 04A–04D 的统计单位不同，请分图介绍。图 06、07、18 只用于历史回看。图 09、10、20 是未独立审核的开发与探测题结果。图 12 引用存档验收数据，绘图过程没有重新调用 Agent 或真实 API。图 19 是一次既有历史调用记录。
