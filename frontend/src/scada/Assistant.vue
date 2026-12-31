<script setup lang="ts">
import {computed,ref,onUnmounted,nextTick} from 'vue'
import {ArrowUp,ChevronDown,Wrench,Clock3,LoaderCircle,MessagesSquare,CornerDownRight,Check,ScanSearch} from 'lucide-vue-next'
import ToolDetails from './ToolDetails.vue'
import {watchTools,command,lastActions} from './agentStream'
import {friendly} from '../api'
import {post,short,num,type Answer,type Analysis,type History,type Period,type Action} from './data'
const props=defineProps<{m:Analysis|History;period?:Period;catalog:Action[]}>()
const emit=defineEmits<{locate:[string]}>()
const ctrl=new AbortController()
const q=ref(''),busy=ref(false),error=ref(''),panel=ref<HTMLElement>()
const messages=ref<{text:string;result:Answer}[]>([])
const source=computed(()=>props.m.kind==='history'?'独立检测归档':props.m.scope.dataset_id)
const questions=computed(()=>props.m.kind==='history'?['为什么离线结果和提前预警看起来不一致？',
  props.m.sampling?.missing?'数据间断能证明停机吗？':'没预警说明设备一定正常吗？',
  ...(props.m.sampling?.missing?['补检缺口前后的功率采样']:[])]:
  [props.period?'为什么把这段标出来？':'同样风速下表现如何？',
  props.m.counts.excluded.state_missing?'这里是不是停机了整整一天？':'这段时间有哪些运行状态？',
  props.m.reason_codes.length?'为什么这段不能分析？':'为什么排除了这些点？','参照曲线怎么计算？'])
const actions=computed(()=>[...props.catalog,...props.m.trace.actions,...messages.value.flatMap(x=>x.result.trace.actions)])
const descriptions:Record<string,string>={completed:'执行完成',cached:'缓存命中',requested:'已请求',insufficient:'证据不足'}
const active=ref(''),link=ref(''),stop=ref(''),live=ref<Action[]>([]),cancelling=ref(false)
let feed:AbortController|undefined
async function cancel(){
  if(!active.value||cancelling.value)return
  cancelling.value=true
  try{
    await command('/'+active.value+'/cancel',props.m.task_id)
  }catch(e){error.value=friendly(e);cancelling.value=false}
}
onUnmounted(()=>{
  if(active.value)void cancel()
  feed?.abort()
  ctrl.abort()
})
async function send(text:string){
  const query=text.trim()
  if (!query || busy.value)return
  busy.value=true;error.value='';q.value=query
  try {
    const m=props.m
    live.value=[];stop.value='';link.value='连接中';cancelling.value=false
    const {run_id}=await command('',m.task_id,ctrl.signal)
    if(ctrl.signal.aborted)return
    active.value=run_id
    feed=new AbortController()
    void watchTools(m.task_id,run_id,feed.signal,e=>{
      if(active.value!==run_id)return
      if(e.action){
        const i=live.value.findIndex(a=>a.tool_call_id===e.action!.tool_call_id)
        if(i===-1)live.value.push(e.action)
        else live.value[i]=e.action
      }
      if(e.reason)stop.value=e.reason
    },s=>{if(active.value===run_id)link.value=s})
    const r=await post<Answer>('/chat',{query,run_id,task_id:m.task_id,evidence_id:props.period?.evidence_id},ctrl.signal)
    if(ctrl.signal.aborted)return
    if(!r.validated || r.trace.run_id!==run_id || r.task_id!==m.task_id || !r.citations.every(id=>m.evidence_ids.includes(id)))throw new Error('证据已变化，请重新分析。')
    live.value=[];stop.value=''
    messages.value.push({text:query,result:r});q.value=''
    await nextTick()
    if(panel.value)panel.value.scrollTop=panel.value.scrollHeight
  } catch(e){
    if(ctrl.signal.aborted)return
    feed?.abort()
    error.value=friendly(e)
    // HTTP 失败可能早于最后一帧。用同一轮的已提交快照核对终态，断网时保留已知记录。
    if(active.value){
      const last=await lastActions(active.value,props.m.task_id,ctrl.signal).catch(()=>undefined)
      if(last){live.value=last.rows;stop.value=last.reason||''}
      else live.value=live.value.filter(a=>!['queued','running'].includes(a.status))
    }
  }
  finally{
    feed?.abort();active.value='';busy.value=false;link.value=''
  }
}
</script>

<template>
  <section class="sheet assistant">
    <div class="head"><h2><MessagesSquare/>复核助手</h2><small class="local">本地规则</small></div>
    <div class="context">
      <div><ScanSearch/>{{source}}<span v-if="m.scope.event_id!=null">事件 {{m.scope.event_id}}</span></div>
      <p v-if="period">已定位 {{period.evidence_id.split('-')[0]}} · {{short(period.start)}} – {{short(period.last)}}<br>片段用于定位，出力统计仍按整个选区计算。</p>
      <p v-else-if="m.kind==='raw'">{{short(m.scope.start)}} – {{short(m.scope.end)}} · {{num(m.counts.comparable)}} 个可比点</p>
      <p v-else>{{m.aligned?'三路归档与原文件时间轴已核实':'时间轴未核实，仅分列展示'}}</p>
    </div>
    <div ref="panel" class="messages" aria-live="polite">
      <article v-for="({text,result},i) in messages" :key="i">
        <div class="question">{{text}}</div>
        <p>{{result.answer}}</p>
        <small v-for="c in result.checks" :key="c.side">{{c.side}} · {{short(c.start)}} – {{short(c.end)}} · {{c.count}} 点<br></small>
        <p class="caution" v-if="result.partial">已核对 {{result.partial.obtained.length}} 项证据。{{result.partial.missing}}。{{result.partial.advice}}</p>
        <button class="ref" v-for="id in result.citations" :key="id" @click="emit('locate',id)" :title="id">
          <CornerDownRight/>{{id.split('-')[0]}} · 定位证据
        </button>
        <ToolDetails :rows="result.trace.actions" :remaining="result.trace.remaining" :stop="result.trace.stop_reason"/>
      </article>
    </div>
    <ToolDetails v-if="active||live.length||stop" :rows="live" :pending="busy" :connection="link" :stop="stop"/>
    <button v-if="active" :disabled="cancelling" class="ref" @click="cancel">{{cancelling?'正在取消…':'取消执行'}}</button>
    <div class="prompts">
      <button v-for="text in questions" :key="text" @click="send(text)" :disabled="busy">{{text}}<CornerDownRight/></button>
    </div>
    <div v-if="error" class="warning" role="alert">{{error}}</div>
    <form @submit.prevent="send(q)">
      <input aria-label="追问依据" maxlength="1800" placeholder="追问当前证据…" v-model="q" :disabled="busy"/>
      <button aria-label="发送" :disabled="!q.trim()||busy"><LoaderCircle v-if="busy" class="spin"/><ArrowUp v-else/></button>
    </form>
    <details class="calls">
      <summary><Wrench/>工具记录 · {{actions.length}} 次<span><Clock3/>{{actions.reduce((sum,a)=>sum+a.latency_ms,0).toFixed(0)}} ms</span><ChevronDown/></summary>
      <div v-for="(a,i) in actions" :key="i">
        <b><Wrench/>{{a.action}}<span><Check v-if="a.status==='completed'"/>{{descriptions[a.status]}}</span></b>
        <code>{{a.tool}}</code>
        <small>{{a.source}} · 样本 {{num(a.samples)}} · {{a.latency_ms.toFixed(2)}} ms</small>
        <small>重试 {{a.retries}} 次 · 新证据 {{a.new_evidence}} · 剩余工具额度 {{a.remaining.tools}}</small>
      </div>
    </details>
  </section>
</template>
