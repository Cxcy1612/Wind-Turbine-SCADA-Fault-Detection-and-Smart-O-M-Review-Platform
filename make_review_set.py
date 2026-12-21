"""生成待审草稿。共用测点、主题或同义改写绑定同一组，独立测试集永不写入。"""
import json
from src.paths import PROJECT
from src.knowledge.knowledge_repository import KnowledgeRepository

# 真实描述表中人工挑选的易混淆对。中文名称只用于提问，英文物理名称直接取自知识库。
PAIRS = [
    ("sensor_139", "sensor_140", "高压电网第一相电压有效值", "高压电网第二相电压有效值"),
    ("sensor_128", "sensor_129", "高压电网第二相电流有效值", "高压电网第三相电流有效值"),
    ("power_6", "reactive_power_122", "高压电网有功功率", "高压电网无功功率"),
    ("sensor_217", "sensor_218", "轮毂24伏直流电压", "机舱24伏直流电压"),
    ("sensor_90", "sensor_92", "机舱纵向振动1", "机舱横向振动1"),
    ("sensor_228", "sensor_233", "发电机冷却水入口温度1", "发电机冷却水出口温度1"),
    ("sensor_117", "sensor_118", "齿轮箱油压入口1", "齿轮箱油压入口2"),
    ("sensor_189", "sensor_190", "齿轮箱入口油温1", "齿轮箱入口油温2"),
    ("sensor_199", "sensor_201", "定子绕组U1温度", "定子绕组V1温度"),
    ("sensor_12", "sensor_14", "轴1电池放电电流", "轴3电池放电电流"),
    ("sensor_27", "sensor_28", "偏航电机A电流", "偏航电机B电流"),
    ("sensor_23", "sensor_24", "水冷却器泵1电流", "水冷却器泵2电流"),
]
TOPICS = [
    ("power.balance", "电压不平衡需要哪些测量信息", "三相不对称可只用单相电压判断吗", "voltage imbalance 与正负序有什么关系"),
    ("power.rms stats.spread", "电压有效值和波动程度如何区分", "均方根和离散程度能互相替代吗", "RMS voltage 与 standard deviation 有何区别"),
    ("care.window stats.spread", "十分钟内的最大值能反映整个分布吗", "同一时段均值和标准差分别表示什么", "SCADA 的 avg 和 std 如何一起看"),
    ("ae.error ae.alert", "重构误差高就能确认故障吗", "重构残差能直接定位损坏部件吗", "reconstruction error 是故障诊断吗"),
    ("scada.shift scada.regressor", "多个测点一起突变需要核实什么", "共同输入漂移会影响几个校正通道吗", "sensor drift 会干扰其他测点吗"),
    ("care.zeros", "状态码长期不更新应核对什么", "通信中断时零读数有什么局限", "missing data 可表现为零值吗"),
    ("care.fields", "匿名通道如何查出物理单位", "怎么把测点编号对应到量纲", "feature description 怎样帮助识别匿名信号"),
    ("ae.alert scada.shift", "维护后的信号跳变可能触发误报吗", "设定改变与告警同时出现应该核对什么", "change point 和 false positive 如何联系起来"),
    ("stats.spread", "标准差会被少量极端点影响吗", "离散程度变大能判断均值的方向吗", "standard deviation 的量纲是什么"),
    ("ae.error scada.regressor", "重构误差同时升高可能有共用输入吗", "多路残差能独立指向多个部件吗", "Autoencoder 多测点异常如何核对共享信号"),
]
NEGATIVES = {
    "out_of_domain": ["日食是怎样形成的", "水星的轨道周期是多少", "如何制作提拉米苏", "古典诗词如何押韵",
                      "How does photosynthesis work", "象棋将军有哪些规则", "如何给相机设置白平衡",
                      "二次方程怎么求根", "意大利面需要煮多久", "如何调音小提琴", "鲸鱼如何呼吸", "月球表面有多少陨石坑"],
    "insufficient": ["偏航电机安装螺栓扭矩是多少", "提供本机组叶片更换工单", "列出变流器维修步骤",
                     "齿轮箱滤芯备件料号是什么", "液压泵拆装需要哪款工具", "提供机舱电池维修手册页码",
                     "sensor_999999_avg 的测量单位是什么", "查询同机组未审核的历史故障案例",
                     "轮毂检修步骤和油品型号是什么", "只凭温度能确定故障根因吗", "发电机轴承更换报价是多少",
                     "给出高压电网测点的维修记录编号"],
}


def generate():
    docs = {d.doc_id: d for d in KnowledgeRepository().documents}
    rows = []

    def put(group, kind, text, ids, split="draft_dev"):
        if not set(ids) <= docs.keys():
            raise ValueError("候选不存在")
        rows.append(dict(query_id=f"Q35-{len(rows)+1:03d}", query=text+"?", query_type=kind,
                         group_id=group, split=split, candidate_doc_ids=ids, reviewed_relevant_doc_ids=[],
                         relevance_grade={}, review_status="pending", reviewer_notes=""))

    for i, (a, b, first, second) in enumerate(PAIRS):
        group = f"pair{i+1}"
        split = "draft_dev" if i < 8 else "draft_reserved"
        for sensor, zh in ((a, first), (b, second)):
            key = "C." + sensor
            put(group, "exact_sensor", f"{sensor} 的物理说明和单位是什么", [key], split)
            put(group, "natural", f"哪个测点记录{zh}", [key], split)
            put(group, "cross_language", f"{docs[key].title} 对应哪个基础信号", [key], split)
        put(group, "confusable", f"{a} 和 {b} 中哪个对应{first}，另一个记录什么", ["C."+a, "C."+b], split)
    for i, (refs, natural, synonym, mixed) in enumerate(TOPICS):
        group, ids = f"concept{i+1}", refs.split()
        put(group, "multi_source" if len(ids)>1 else "natural", natural, ids)
        put(group, "synonym", synonym, ids)
        put(group, "cross_language", mixed, ids)
    for kind, questions in NEGATIVES.items():
        for q in questions:
            put(kind, kind, q, [])
    return rows


if __name__ == "__main__":
    rows = generate()
    with (PROJECT/"evaluation/review_phase35.json").open("x", encoding="utf8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print(len(rows))
