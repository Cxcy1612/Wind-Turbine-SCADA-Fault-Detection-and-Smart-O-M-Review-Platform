<script setup lang="ts">
import {computed, ref} from 'vue'
import {Layers3, Waves, Activity, Clock3, BookOpen, X, ShieldAlert, ScanLine, ArrowUpRight, AlertCircle} from 'lucide-vue-next'
import {fmt, labels, stamp, type Detail} from './api'

const props = defineProps<{event: Detail}>()
const trace = ref<HTMLDialogElement>()
const missing = computed(() => props.event.gaps?.filter(g => g.inside_interval)
  .reduce((n,g) => n + g.missing_grid_steps, 0))
const cue = computed(() => props.event.convae.detected == null ? '依据不足'
  : props.event.convae.detected ? '已预警' : '未检出预警')
</script>

<template>
  <section class="panel evidence">
    <div class="section-head">
      <h2 class="event-title"><span>事件 {{event.event_id}}</span><i/><span>{{event.asset_id}} 号机组</span></h2>
      <button class="link" @click="trace?.showModal()"><BookOpen/>证据溯源<ArrowUpRight/></button>
    </div>
    <div class="window"><Clock3/>分析窗口 <span>{{stamp(event.analysis_window.start)}} 至 {{stamp(event.analysis_window.end)}}</span></div>

    <div class="compare">
      <div class="metric">
        <h3><ScanLine/>离线检测</h3>
        <strong :class="event.offline?.status">{{event.offline ? labels[event.offline.status] : '依据不足'}}</strong>
        <div>{{event.offline ? '平均异常概率 ' + (event.offline.probability*100).toFixed(2)+'%' : '缺少离线判断'}}</div>
      </div>
      <div class="metric">
        <h3><Activity/>流式检测</h3>
        <strong>{{event.streaming ? event.streaming.count+' 段' : '依据不足'}}</strong>
        <div>{{event.streaming ? '关联告警 · '+(event.streaming.meaningful?'含有效告警':'无有效告警') : '缺少关联告警记录'}}</div>
      </div>
      <div class="metric">
        <h3><Waves/>ConvAE 预警</h3>
        <strong :class="{review_required:event.convae.detected}">{{cue}}</strong>
        <div v-if="event.convae.lead_days!=null">较窗口起点提前 {{fmt(event.convae.lead_days)}} 天</div>
        <div v-else>{{event.convae.detected===false ? '回看期 '+event.convae.lookback_days+' 天' : '无可用回看证据'}}</div>
      </div>
    </div>

    <div class="judgement" :data-status="event.fusion_status">
      <div class="judgement-title"><Layers3/>Fusion 原判
        <span :class="['badge',event.fusion_status]">{{labels[event.fusion_status]}}</span>
        <b v-if="event.model_conflict" class="conflict"><ShieldAlert/>模型冲突</b>
        <b v-else class="no-conflict">无模型冲突</b>
      </div>
      <p>{{event.reason}}</p>
    </div>
    <div class="limits"><AlertCircle/><span><strong v-if="missing">窗口内缺少 {{missing}} 个采样点。</strong>{{event.limitations.join('')}}</span></div>

    <dialog ref="trace" aria-label="证据溯源" @click.self="trace?.close()">
      <div class="drawer">
        <div class="section-head"><h2><BookOpen/>证据溯源</h2><button class="icon" aria-label="关闭" @click="trace?.close()"><X/></button></div>
        <p>{{event.source==='example'?'合成示例':'历史归档'}} · {{event.farm_id}} 风场 · {{event.asset_id}} 号机组 · 事件 {{event.event_id}}</p>
        <ul class="sources"><li v-for="(title,key) in event.sources" :key="key"><code>{{key}}</code>{{title}}</li></ul>
        <h3>统计口径</h3>
        <p>参考时刻取分析窗口起点。{{event.streaming?'流式关联统计保留归档的前后 '+event.streaming.buffer_hours+' 小时缓冲口径，关联段数与有效告警判断分开显示。':''}}</p>
        <p v-if="event.convae.detected">ConvAE 在 {{event.convae.lookback_days}} 天回看期内累计预警 {{event.convae.hours}} 小时。回看期可能与校准期重叠，只用于历史复核。</p>
        <template v-if="event.sensors.length">
          <h3>预警期测点平均重构误差</h3>
          <div class="sensor" v-for="s in event.sensors" :key="s.feature"><code>{{s.feature}}</code><b>{{s.mean_error.toFixed(5)}}</b></div>
          <p>重构误差只作为异常线索，不能确认测点损坏。</p>
        </template>
        <h3>采样间断审计</h3>
        <p v-if="!event.gaps?.length">{{event.gaps?'截至窗口末未记录间断。':'缺少间断审计表。'}}</p>
        <p v-for="g in event.gaps" :key="g.previous_time">{{g.inside_interval?'窗口内':'窗口外'}} · {{g.previous_time}} 至 {{g.next_time}} 缺少 {{g.missing_grid_steps}} 个采样点</p>
      </div>
    </dialog>
  </section>
</template>
