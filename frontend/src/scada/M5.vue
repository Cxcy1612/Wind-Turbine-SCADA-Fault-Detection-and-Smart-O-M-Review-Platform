<script setup lang="ts">
import {computed,ref,onMounted,onUnmounted} from 'vue'
import {Wind,Download,Play,Plus,MessageSquareText} from 'lucide-vue-next'
import {bindForecastSession,session_id,type Action} from './data'
import {call} from './forecast'
import {applyEvent,monitor,labels,type Detail,type Link} from './jobStream'
import ToolDetails from './ToolDetails.vue'
import VirtualPanel from './VirtualPanel.vue'
import M5Plot from './M5Plot.vue'
import './similarity.css'
import './m5.css'
type V=number|null
interface D{id:string;asset:string;farm:string;start:string;end:string;target:string}
interface Bin{bin:number;lo:number;hi:number;raw:{n:number;p10:V;p50:V;p90:V;sd:V};relative:{p10:V;p50:V;p90:V};hour:{n:number;p50:V};stability:V;temp:{p50:V};delta:{p50:V};vibration:{p50:V}}
interface R{scope:{asset_id:string;dataset_id:string;width:number};evidence_id:string;reference:V;counts:{total:number;valid:number;states:Record<string,number>;excluded:Record<string,number>};bins:Bin[]}
interface Compare{common:number[];all_bins:number[];stable:number[];reason:string;summary:{common_n:number;unmatched:number;coverage:V;relative:V;stability:V}[];differences:{other:number;mean:V;values:V[]}[]}
interface Report{answer:string;refs:string[];files:R[];comparison:Compare;actions:Action[];task_id:string}
const props=defineProps<{mode:'profiles'|'virtual'}>(),profile=props.mode==='profiles'
const scenarios=profile?['同风速条件下哪台风机出力更高？','哪台风机的功率波动更小？','哪些运行区间不具备比较条件？']:['哪些传感器可以辅助估计目标温度？','连续缺失24小时后估计误差是多少？','为什么某段数据无法估计？']
const items=ref<D[]>([]),farm=ref('C'),selected=ref<D[]>([]),width=ref(.5),minimum=ref(30),state=ref(0)
const available=computed(()=>items.value.filter(d=>d.farm===farm.value))
const ctrl=new AbortController(),busy=ref(false),err=ref(''),job=ref<Detail>(),link=ref<Link>('closed'),report=ref<Report>(),question=ref('')
const running=computed(()=>job.value&&['queued','running'].includes(job.value.status))
const locked=computed(()=>busy.value||running.value)
const result=computed(()=>report.value!.comparison)
const colors=['#12619a','#c25c14','#058879','#8956af','#bf4774']
const fmt=(x:V,scale=1)=>x==null?'—':(x*scale).toFixed(scale===1?4:2)
const req=<T,>(path:string,body?:object,init=false)=>call<T>('/api/m5'+path,ctrl.signal,body,init)
async function act(fn:()=>Promise<void>){
 if(busy.value)return
 busy.value=true;err.value=''
 try{await fn()}catch(e){if(!ctrl.signal.aborted)err.value=(e as Error).message}finally{busy.value=false}
}
function clear(){job.value=undefined;report.value=undefined;question.value='';err.value=''}
function choose(){
 clear()
 const first=available.value.find(d=>d.id==='C-1'&&d.asset==='53')||available.value[0]
 const peer=first&&available.value.find(d=>d.asset!==first.asset)
 selected.value=first?[{...first},...profile&&peer?[{...peer}]:[]]:[]
}
function change(i:number,id:string){clear();selected.value[i]={...items.value.find(d=>d.id===id)!}}
function add(){const next=available.value.find(d=>!selected.value.some(x=>x.id===d.id));if(next){clear();selected.value.push({...next})}}
const status=(id:string)=>call<Detail>('/api/jobs/'+id,ctrl.signal)
let stream:AbortController|undefined
async function watchTask(id:string){
 stream?.abort()
 const signal=(stream=new AbortController()).signal
 job.value=await status(id)
 const finish=async()=>{
  if(signal.aborted||job.value?.task_id!==id)return
  link.value='closed'
  job.value=await status(id)
  if(job.value.status==='completed')report.value=await req<Report>('/'+id+'/result')
 }
 if(!running.value){await finish();return}
 void monitor(id,{signal,state:s=>link.value=s,receive:e=>{if(job.value)job.value=applyEvent(job.value,e)},
 poll:async()=>{const j=await status(id);if(!signal.aborted)job.value=j;return !running.value},
 terminal:()=>!running.value}).then(finish).catch(e=>{if(!signal.aborted)err.value=e.message})
}
async function submit(){
 clear()
 const data={dataset_ids:selected.value.map(d=>d.id),periods:profile?Object.fromEntries(selected.value.map(d=>[d.id,{start:d.start,end:d.end}])):{},width:width.value,minimum:minimum.value,state:state.value,idempotency_key:crypto.randomUUID().replaceAll('-','')}
 const r=await req<{task_id:string}>('/jobs',data)
 await watchTask(r.task_id)
}
async function control(a:string){
 const id=job.value!.task_id
 stream?.abort()
 await call('/api/jobs/'+id+'/'+a,ctrl.signal,{})
 await watchTask(id)
}
async function init(){
 const k='m5-'+props.mode
 const open=(thread_id:string|null)=>req<{thread_id:string;task_id:string|null}>('/session',{thread_id,mode:props.mode},true)
 const saved=sessionStorage.getItem(k),s=await open(saved).catch(e=>{if(!saved)throw e;return open(null)})
 sessionStorage.setItem(k,s.thread_id);bindForecastSession(s.thread_id)
 items.value=await req<D[]>('/catalog')
 choose()
 if(s.task_id){
  const j=await status(s.task_id)
  const p=j.params as unknown as {dataset_ids:string[];periods:Record<string,{start:string;end:string}>;width:number;state:number;minimum:number}
  selected.value=p.dataset_ids.map(id=>({...items.value.find(d=>d.id===id)!,...p.periods[id]}))
  farm.value=selected.value[0].farm;width.value=p.width;minimum.value=p.minimum;state.value=p.state
  await watchTask(s.task_id)
 }
}
async function ask(query:string){
 if(!query.trim())return
 const r=report.value!
 const a=await req<{answer:string}>('/'+r.task_id+'/ask',{query})
 r.answer=a.answer;question.value=''
}
function locate(id:string){document.getElementById(id)?.scrollIntoView({behavior:'smooth',block:'center'})}
async function download(){
 const id=report.value!.task_id
 const r=await fetch('/api/m5/'+id+'/points',{headers:{'X-Thread-ID':session_id},signal:ctrl.signal})
 if(!r.ok)throw Error('导出失败，请重试。')
 const a=document.createElement('a');a.href=URL.createObjectURL(await r.blob());a.download=props.mode+'-'+id+'.csv';a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
// 缺箱也应占横轴上的位置，不能把两个不相邻的风速区间连起来。
const axis=computed(()=>{
 const bins=result.value.all_bins
 if(!bins.length)return []
 const lo=bins[0],hi=bins[bins.length-1]
 return Array.from({length:hi-lo+1},(_,i)=>i+lo)
})
const ticks=computed(()=>axis.value.map(k=>String(k*width.value)))
const common=computed(()=>axis.value.map(k=>result.value.common.includes(k)))
function tracks(stable=false){
 return report.value!.files.map((r,i)=>{
  const bins=axis.value.map(k=>r.bins.find(b=>b.bin===k))
  return {label:r.scope.dataset_id,color:colors[i],y:bins.map((b,j)=>!b?null:stable?result.value.stable.includes(b.bin)?b.stability:null:common.value[j]?b.relative.p50:null),
   lo:stable?undefined:bins.map(b=>b?.relative.p10??null),hi:stable?undefined:bins.map(b=>b?.relative.p90??null)}
 })
}
const diffs=computed(()=>result.value.differences.map(d=>({label:'首台 − '+report.value!.files[d.other].scope.dataset_id,color:colors[d.other],y:axis.value.map(k=>d.values[result.value.common.indexOf(k)]??null)})))
onMounted(()=>act(init));onUnmounted(()=>{stream?.abort();ctrl.abort()})
</script>
<template>
<header class="top m4head m3nav"><div class="shell"><h1><span><Wind/></span>风电 SCADA <i/> 运行复核台</h1>
<nav><a href="/">历史回顾</a><a href="/?mode=similarity">相似历史检索</a><a :class="{active:profile}" href="/?mode=profiles">机组对标</a><a :class="{active:!profile}" href="/?mode=virtual">虚拟传感器实验</a></nav></div></header>
<main class="shell m4 m5">
<div class="m4row"><h2 class="m4title">{{profile?'历史同工况分布对比':'虚拟传感器实验'}}</h2><small>本地 SCADA　 /　十分钟采样　 /　历史研究</small></div>
<section class="sheet">
<fieldset :disabled="locked" @change="clear" @input="clear">
<div class="m5row">
<label>风场<select v-model="farm" @change="choose"><option v-for="f in profile?['C','B']:['C','B','A']">{{f}}</option></select></label>
<template v-if="profile">
<label>运行状态<select v-model="state"><option :value="0">0 · 正常生产</option><option :value="1">1 · 限功率</option><option :value="2">2 · 空转等待</option></select></label>
<label>风速箱宽 (m/s)<select v-model="width"><option v-for="v in [.25,.5,1,2]" :value="v">{{v}}</option></select></label>
<label>每箱最少样本<input type="number" min="2" max="10000" v-model.number="minimum"></label>
<button @click="add" :disabled="selected.length>=5"><Plus/>添加文件</button></template>
<small v-else>本文件内按时间依次训练、校准、测试。估计结果与实测分开保存。</small>
</div>
<div v-for="(d,i) in selected" class="m5row">
<label>机组与历史文件<select :value="d.id" @change="change(i,($event.target as HTMLSelectElement).value)">
<option v-for="x in available" :value="x.id" :disabled="selected.some((y,j)=>i!==j&&y.id===x.id)">{{x.asset}} 号机组　/　{{x.id.split('-')[1]}}.csv</option></select></label>
<template v-if="profile"><label>开始格<input type="datetime-local" step="600" v-model="d.start"></label><label>结束格（含）<input type="datetime-local" step="600" v-model="d.end"></label>
<button v-if="selected.length>2" @click="selected.splice(i,1);clear()">移除</button></template>
<strong v-else>目标 · {{d.target}}</strong>
</div>
</fieldset>
<div class="m4row"><small>{{profile?'匿名时间轴分列。A 场状态未核实。功率按各文件状态 0 的 P95 归一，不作绝对排名。':'仅使用同期独立测点。真实缺口不作为修复准确率样本。'}}</small>
<button class="go" :disabled="locked||!selected.length" @click="act(submit)"><Play/>{{profile?'开始对标':'运行遮挡实验'}}</button></div>
<p v-if="!busy&&!selected.length">本地无符合条件的文件。</p>
</section>
<p v-if="err" class="warning" role="alert">{{err}}</p>
<div v-if="job" class="m4row"><strong>{{labels[job.status]}} · {{job.counts.completed}} / {{job.total}} 份 {{running?' · '+link:''}} {{job.recovered?' · 已恢复':''}}</strong>
<button v-if="running" @click="act(()=>control('cancel'))">取消</button><button v-if="job.status==='cancelled'" @click="act(()=>control('resume'))">继续</button><button v-if="['partial','failed'].includes(job.status)" @click="act(()=>control('retry'))">重试失败项</button>
<button v-if="report" @click="act(download)"><Download/>导出 CSV</button></div>
<template v-if="report">
<template v-if="profile">
<section class="sheet">
<div class="m4row"><h2>相对功率 · P50 与 P10–P90</h2><strong>{{result.common.length}} 个共同箱</strong></div>
<p class="warning" v-if="result.reason">{{result.reason}}</p>
<div class="m5grid"><M5Plot :ticks="ticks" :shade="common" :tracks="tracks()" unit="风速箱下界 (m/s) · 绿色为共同范围"/>
<div class="m5side"><div v-for="(s,i) in result.summary"><b :style="{color:colors[i]}">{{selected[i].asset}} 号 · {{selected[i].id}}</b>　共同 {{s.common_n}} / {{report.files[i].counts.valid}} 格
<p>覆盖 {{fmt(s.coverage,100)}}%　等权 P50 {{fmt(s.relative)}}　波动 {{fmt(s.stability)}}</p></div>
<p v-for="d in result.differences">首台 − {{selected[d.other].id}}　等权差 <b>{{fmt(d.mean)}}</b></p></div></div>
</section>
<section class="sheet m5two"><div><h2>逐箱相对功率差</h2><M5Plot :ticks="ticks" :tracks="diffs" zero unit="风速箱下界 (m/s)"/></div>
<div><h2>稳定性 · 连续一小时标准差中位数</h2><M5Plot :ticks="ticks" :tracks="tracks(true)" unit="风速箱下界 (m/s) · 相对尺度"/></div></section>
</template>
<VirtualPanel v-else :file="report.files[0]"/>
<section class="sheet"><h2><MessageSquareText/> 证据问答</h2><div class="m5row"><button v-for="q in scenarios" @click="act(()=>ask(q))">{{q}}</button></div><p id="answer">{{report.answer}}</p>
<div class="m5row"><button v-for="id in report.refs" @click="locate(id)">{{id}} ↗</button></div>
<form class="m5row" @submit.prevent="act(()=>ask(question))"><input placeholder="追问当前结果" v-model="question" maxlength="200"><button class="go">提问</button></form>
<ToolDetails :rows="report.actions"/></section>
<template v-if="profile"><section class="sheet" v-for="(r,i) in report.files" :id="r.evidence_id">
<h2>{{selected[i].asset}} 号 · {{r.scope.dataset_id}}　逐箱证据</h2>
<p>时间格 {{r.counts.total}} · 有效 {{r.counts.valid}} · 非共同 {{result.summary[i].unmatched}} · 未知状态或断采 {{r.counts.excluded.unknown}} · 其他状态 {{r.counts.excluded.state}} · 无效风速 {{r.counts.excluded.wind}} · 无效功率 {{r.counts.excluded.power}}</p>
<p>状态占比　<span v-for="(v,k) in r.counts.states">{{k==='unknown'?'未知':k}} 码 {{(v/r.counts.total*100).toFixed(1)}}%　</span>参考值 {{fmt(r.reference)}}</p>
<small>功率为原始尺度。{{farm==='C'?'冷却空气温度及环境温差为 °C，振动为 m/s²':'轮毂温度原单位未核实，不算温差，振动为 mG'}}。— 表示无有效值。</small>
<div class="m5table"><table><thead><tr><th v-for="h in ['风速 m/s','样本','P10','P50','P90','标准差','一小时格数','小时波动','温度 P50','温差 P50','振动 P50']">{{h}}</th></tr></thead>
<tbody><tr v-for="b in r.bins" :class="{good:result.common.includes(b.bin)}"><td>{{b.lo}}–{{b.hi}}</td><td>{{b.raw.n}}</td><td v-for="v in [b.raw.p10,b.raw.p50,b.raw.p90,b.raw.sd]">{{fmt(v)}}</td><td>{{b.hour.n}}</td><td v-for="v in [b.hour.p50,b.temp.p50,b.delta.p50,b.vibration.p50]">{{fmt(v)}}</td></tr></tbody></table></div>
</section></template>
</template>
</main>
</template>
