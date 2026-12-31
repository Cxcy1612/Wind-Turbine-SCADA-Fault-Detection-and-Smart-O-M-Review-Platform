<script setup lang="ts">
import {computed} from 'vue'
import {Activity,Radio,ScanLine,BookOpen} from 'lucide-vue-next'
import {when,percent,type History} from './data'
import {labels} from '../api'
const props=defineProps<{m:History}>()
const off=computed(()=>props.m.cards.get_offline_prediction)
const stream=computed(()=>props.m.cards.get_streaming_episodes)
const ae=computed(()=>props.m.cards.get_early_warning)
</script>
<template>
  <div class="records">
    <div v-if="!m.aligned" class="warning">时间轴未核实 · 仅展示各自归档，禁止叠加和跨来源计算。</div>
    <div v-if="m.sampling" id="D0" :class="m.sampling.missing?'warning':'sub'">
      D0 · 原始采样核对　{{m.sampling.missing?'窗口内缺少 '+m.sampling.missing+' 个采样点，合计 '+m.sampling.hours+' 小时。缺测不能证明停机。':'窗口内未记录缺行。'}}
    </div>
    <section id="D1" class="sheet">
      <div class="head"><h2><ScanLine/>离线故障检测</h2><code>D1</code></div>
      <template v-if="off">
        <div class="record-metrics"><b>{{labels[off.status as keyof typeof labels]||off.status}}</b><span>平均异常概率 <strong>{{percent(off.probability)}}</strong></span><span>{{off.samples}} 次交叉验证预测</span></div>
        <p>分析窗口　{{when(off.start)}} 至 {{when(off.end)}}</p>
        <small><BookOpen/>{{off.source}}</small>
      </template><p v-else>缺少或无法核验离线检测结果。</p>
    </section>
    <section id="D2" class="sheet">
      <div class="head"><h2><Activity/>流式异常回放</h2><code>D2</code></div>
      <template v-if="stream">
        <div class="record-metrics"><b>{{stream.count===null?'关联口径不足':stream.count+' 段关联告警'}}</b><span>{{stream.meaningful?'有':'无'}}窗口内有效告警</span><span>全文件 {{stream.samples}} 段</span></div>
        <p>分析窗口　{{when(stream.start)}} 至 {{when(stream.end)}}</p>
        <p v-if="stream.buffer_hours!=null">关联范围含前后各 {{stream.buffer_hours}} 小时缓冲区，与窗口内有效告警口径分开。</p>
        <details v-if="stream.episodes.length"><summary>展开关联段</summary><p v-for="e in stream.episodes">{{when(e.start)}} 至 {{when(e.end)}}</p></details>
        <small><BookOpen/>{{stream.source}}</small>
      </template><p v-else>缺少或无法核验流式告警表。</p>
    </section>
    <section id="D3" class="sheet">
      <div class="head"><h2><Radio/>ConvAE 提前预警</h2><code>D3</code></div>
      <template v-if="ae">
        <div class="record-metrics"><b>{{ae.detected?'已检出预警':'未检出预警'}}</b>
          <span>最早提前量 <strong>{{ae.lead_days==null?'—':ae.lead_days.toFixed(2)+' 天'}}</strong></span></div>
        <p>回看窗口　{{when(ae.lookback_start)}} 至 {{when(ae.start)}}</p>
        <p v-for="(e,i) in ae.episodes" :key="i">{{when(e.start)}} 至 {{when(e.end)}} · 首末跨度 {{e.span_hours}} 小时 · {{e.windows}} 个小时窗口</p>
        <p>{{ae.detected?'窗口数来自原始预警段，首末跨度按时刻相减。预警不能确认部件损坏。':'未检出不能证明设备正常。'}}</p>
        <small><BookOpen/>{{ae.source}}</small>
      </template><p v-else>缺少或无法核验预警记录，不能判断是否检出。</p>
    </section>
  </div>
</template>
