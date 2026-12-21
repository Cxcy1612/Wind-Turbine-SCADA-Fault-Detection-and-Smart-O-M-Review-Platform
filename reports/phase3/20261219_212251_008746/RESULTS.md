# Phase 3 本地 CPU 实测记录

仅限历史复核。候选文档尚未独立审核。以下结果不可当作正式性能指标。未使用测试集调参或打分。

## 开发集探索

6 条查询各测一次，按模式预热。5 条有非空候选，指标只在这些查询上计算。平均时间与 P95 使用全部 6 条。

|组别|Recall@5|Precision@5|Hit@5|MRR@5|NDCG@5|平均 ms|P95 ms|
|---|---:|---:|---:|---:|---:|---:|---:|
|[A BM25](A_dev.json)|0.8000|0.2400|0.8000|0.8000|0.8000|7.6107|11.2838|
|[B Dense](B_dev.json)|0.8667|0.2000|1.0000|1.0000|0.8939|54.3453|158.2091|
|[C RRF](C_dev.json)|0.6667|0.1600|0.8000|0.8000|0.6939|39.7283|48.8013|
|[D RRF + 重排](D_dev.json)|0.9333|0.2400|1.0000|1.0000|0.9408|1043.0912|1519.0195|

开发集中的 voltage unbalance 在 Dense 中把 power.balance 放在第一位，默认 RRF 使其跌出前五，交叉编码器重新排到第一位。无关查询在默认负一阈值下也会得到向量结果，模型分数不表示故障置信度。

## 六个独立问题

### P01 sensor_140_std 是什么？

- [A](A_questions.json)　C.sensor_140
- [B](B_questions.json)　C.sensor_140
- [C](C_questions.json)　C.sensor_140
- [D](D_questions.json)　C.sensor_140

### P02 高压电网第二相电压波动意味着什么？

- [A](A_questions.json)　power.rms、power.balance、stats.spread、C.sensor_214、C.sensor_215
- [B](B_questions.json)　power.rms、power.balance、C.sensor_116、C.sensor_112、C.sensor_114
- [C](C_questions.json)　power.rms、power.balance、stats.spread、C.sensor_223、C.sensor_220
- [D](D_questions.json)　power.rms、stats.spread、power.balance、C.sensor_140、C.sensor_215

### P03 为什么离线检测正常但 ConvAE 产生预警？

- [A](A_questions.json)　ae.alert、ae.error、scada.stop
- [B](B_questions.json)　ae.alert、care.zeros、ae.error、care.window、scada.regressor
- [C](C_questions.json)　ae.alert、ae.error、scada.stop、care.zeros、care.window
- [D](D_questions.json)　ae.alert、scada.load、scada.regressor、stats.spread、care.zeros

### P04 Event 58 为什么需要人工复核？

- [A](A_questions.json)　无
- [B](B_questions.json)　ae.alert、scada.regressor、care.zeros、care.clock、scada.shift
- [C](C_questions.json)　ae.alert、scada.regressor、care.zeros、care.clock、scada.shift
- [D](D_questions.json)　scada.load、ae.alert、scada.regressor、care.fields、scada.shift

### P05 如何区分传感器异常与真实设备故障？

- [A](A_questions.json)　ae.peer、ae.alert、scada.regressor、scada.shift、care.fields
- [B](B_questions.json)　ae.alert、scada.regressor、ae.peer、scada.shift、scada.stop
- [C](C_questions.json)　ae.alert、ae.peer、scada.regressor、scada.shift、care.fields
- [D](D_questions.json)　ae.peer、ae.alert、scada.regressor、care.fields、scada.load

### P06 Event 36 的数据间断是否能够证明设备停机？

- [A](A_questions.json)　scada.stop、care.window、care.clock、care.zeros、care.fields
- [B](B_questions.json)　care.zeros、scada.stop、ae.alert、ae.peer、scada.shift
- [C](C_questions.json)　scada.stop、care.zeros、care.clock、care.window、ae.alert
- [D](D_questions.json)　scada.load、ae.alert、scada.stop、care.zeros、scada.regressor

## 带事件证据的实际复核

每个链接包含原始融合结果、时间间断、来源、所有召回名次及耗时。用户明确给出传感器编号时以其为准。

### 事件 36　Event 36 的数据间断是否能够证明设备停机？

融合结果为 anomaly。

- [A](A_event_36_P06.json)　33.2 ms　scada.stop、care.window、care.clock、care.zeros、care.fields
- [B](B_event_36_P06.json)　54.6 ms　care.zeros、scada.stop、ae.alert、ae.peer、scada.shift
- [C](C_event_36_P06.json)　55.5 ms　scada.stop、care.zeros、care.clock、care.window、ae.alert
- [D](D_event_36_P06.json)　1254.5 ms　scada.load、ae.alert、scada.stop、care.zeros、scada.regressor

### 事件 49　如何区分传感器异常与真实设备故障？

融合结果为 normal。

- [A](A_event_49_P05.json)　28.1 ms　ae.peer、ae.alert、scada.regressor、scada.shift、care.fields
- [B](B_event_49_P05.json)　42.8 ms　ae.alert、scada.regressor、ae.peer、scada.shift、scada.stop
- [C](C_event_49_P05.json)　46.0 ms　ae.alert、ae.peer、scada.regressor、scada.shift、care.fields
- [D](D_event_49_P05.json)　912.0 ms　ae.peer、ae.alert、scada.regressor、care.fields、scada.load

### 事件 55　如何区分传感器异常与真实设备故障？

融合结果为 anomaly。

- [A](A_event_55_P05.json)　30.4 ms　ae.peer、ae.alert、scada.regressor、scada.shift、care.fields
- [B](B_event_55_P05.json)　38.8 ms　ae.alert、scada.regressor、ae.peer、scada.shift、scada.stop
- [C](C_event_55_P05.json)　50.9 ms　ae.alert、ae.peer、scada.regressor、scada.shift、care.fields
- [D](D_event_55_P05.json)　954.8 ms　ae.peer、ae.alert、scada.regressor、care.fields、scada.load

### 事件 58　sensor_140_std 是什么？

融合结果为 review_required。

- [A](A_event_58_P01.json)　0.8 ms　C.sensor_140
- [B](B_event_58_P01.json)　29.0 ms　C.sensor_140
- [C](C_event_58_P01.json)　32.8 ms　C.sensor_140
- [D](D_event_58_P01.json)　91.3 ms　C.sensor_140

### 事件 58　高压电网第二相电压波动意味着什么？

融合结果为 review_required。

- [A](A_event_58_P02.json)　2.9 ms　power.rms、ae.error、C.sensor_139、C.sensor_140、power.balance
- [B](B_event_58_P02.json)　154.7 ms　C.sensor_140、C.sensor_139、power.rms、ae.error、scada.shift
- [C](C_event_58_P02.json)　191.5 ms　power.rms、C.sensor_140、C.sensor_139、ae.error、power.balance
- [D](D_event_58_P02.json)　2242.9 ms　ae.error、power.rms、C.sensor_140、stats.spread、C.sensor_139

### 事件 58　为什么离线检测正常但 ConvAE 产生预警？

融合结果为 review_required。

- [A](A_event_58_P03.json)　2.9 ms　ae.error、C.sensor_139、C.sensor_140、ae.alert、power.rms
- [B](B_event_58_P03.json)　175.5 ms　C.sensor_140、C.sensor_139、ae.error、power.rms、ae.alert
- [C](C_event_58_P03.json)　261.3 ms　C.sensor_140、ae.error、C.sensor_139、ae.alert、power.rms
- [D](D_event_58_P03.json)　2001.6 ms　ae.error、C.sensor_139、C.sensor_140、ae.alert、scada.regressor

### 事件 58　Event 58 为什么需要人工复核？

融合结果为 review_required。

- [A](A_event_58_P04.json)　2.9 ms　ae.error、C.sensor_139、C.sensor_140、power.rms、stats.spread
- [B](B_event_58_P04.json)　172.5 ms　C.sensor_140、C.sensor_139、ae.error、power.rms、scada.shift
- [C](C_event_58_P04.json)　179.9 ms　C.sensor_140、ae.error、C.sensor_139、power.rms、care.window
- [D](D_event_58_P04.json)　2009.9 ms　ae.error、C.sensor_140、C.sensor_139、scada.load、power.rms

## 边界与复现

本机使用量化 ONNX，向量首次编码 254 条，复用 254 条。BGE-M3 和 BGE-Reranker-Base 的实际版本及文件摘要见 [summary.json](summary.json)。原始时序未向量化。

Event 36 的 144 个未覆盖时点不说明设备必然停机。事件 58 的复核要求来自离线与预警证据冲突，不能由知识排序单独得出。无关查询的阈值、相关性标注和同义词覆盖需另行验证。
