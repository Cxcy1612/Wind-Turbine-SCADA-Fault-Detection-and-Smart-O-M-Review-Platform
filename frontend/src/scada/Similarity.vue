<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted,nextTick} from 'vue'
import {Wind,Search,Download,Layers3,MessageCircle,ArrowRight,Activity,History} from 'lucide-vue-next'
import {when,toTime,bindForecastSession,session_id,type Action} from './data'
import {call,pct} from './forecast'
import {applyEvent,monitor,labels,type Detail,type Link} from './jobStream'
import ToolDetails from './ToolDetails.vue'
import CurvePlot from './CurvePlot.vue'
import './similarity.css'
interface Dataset{dataset_id:string;farm:string;asset:string;first:string;last:string;initial:string;wind:boolean}
interface Preview{first:string;last:string;power:(number|null)[]}
interface Data{values:(number|null)[];lo:number|null;hi:number|null;mean:number|null;missing:number}
interface Card{evidence_id:string;start:string;end:string;power:Data;wind:Data;states:Record<string,number>;distance:number;score:number;dtw:number;recall_rank:number;follow_start:string;follow_end:string}
interface Follow{evidence_id:string;source:string;start:string;end:string;power:(number|null)[];observed:number}
interface Answer{answer:string;refs:string[];texts:{doc_id:string;source:string}[];following:Follow[];actions:Action[]}
interface Result{query:Card;matches:Card[];reason:string;counts:{candidates:number};scope:{verified:boolean;power:string;wind:string};task_id:string;frozen:string;following:Follow[];actions:Action[]}
const palette=['#15538c','#008878','#cf6812','#9051bb','#bd4264','#569328']
const colors=(id:string)=>palette[Number(id.slice(1))||0]
const list=ref<Dataset[]>([]),file=ref(''),end=ref(''),hours=ref(6),channels=ref('both'),offset=ref(0)
const selected=ref('W1'),norm=ref(false),preview=ref<Preview>(),result=ref<Result>(),reply=ref<Answer>(),question=ref('')
const current=computed(()=>list.value.find(a=>a.dataset_id===file.value))
const n=computed(()=>hours.value*6), begin=computed(()=>preview.value?toTime(preview.value.first,offset.value*10):'')
const cutoff=computed(()=>begin.value?toTime(begin.value,(n.value-1)*10):'')
const job=ref<Detail>(),link=ref<Link>('closed'),busy=ref(false),error=ref('')
const running=computed(()=>job.value&&['running','queued'].includes(job.value.status))
const locked=computed(()=>busy.value||running.value)
const focus=computed(()=>result.value?.matches.find(m=>m.evidence_id===selected.value))
const axes=computed<('wind'|'power')[]>(()=>channels.value==='both'?['power','wind']:['power'])
const lines=(key:'wind'|'power')=>[result.value!.query,...result.value!.matches].map(c=>({values:c[key].values,id:c.evidence_id,color:colors(c.evidence_id)}))
const fmt=(x?:number|null)=>x==null?'缺测':x.toFixed(4)
const axis=(d:Data)=>fmt(d.lo)+' ~ '+fmt(d.hi)
const states=(c:Card)=>Object.entries(c.states).map(([k,v])=>k+' 码 '+v+' 格').join(' · ')
const ctl=new AbortController()
const request=<T,>(path:string,body?:object,init=false)=>call<T>('/api/similarity'+path,ctl.signal,body,init)
async function act(func:()=>Promise<void>){
 if(busy.value)return
 busy.value=true;error.value=''
 try{await func()}catch(e){if(!ctl.signal.aborted)error.value=(e as Error).message}
 finally{busy.value=false}
}
function clear(){
 result.value=undefined;reply.value=undefined;selected.value='W1';question.value='';job.value=undefined
}
function pick(i:number){if(!locked.value){clear();offset.value=i}}
function span(){clear();offset.value=Math.max(0,(preview.value?.power.length||0)-n.value)}
async function previewAt(){
 clear();preview.value=undefined
 preview.value=await request<Preview>('/preview?dataset_id='+file.value+'&t='+encodeURIComponent(end.value))
 span()
}
async function change(){
 end.value=current.value!.initial
 if(!current.value!.wind)channels.value='power'
 await previewAt()
}
const status=(task:string)=>call<Detail>('/api/jobs/'+task,ctl.signal)
async function finish(task:string){
 if(job.value?.status!=='completed')return
 result.value=await request<Result>('/'+task+'/result')
}
async function watchTask(task:string){
 job.value=await status(task)
 if(!running.value){await finish(task);return}
 void monitor(task,{signal:ctl.signal,state:s=>link.value=s,
   receive:e=>{if(job.value)job.value=applyEvent(job.value,e)},
   poll:async()=>{job.value=await status(task);return !running.value},
   terminal:()=>!running.value
 }).then(async()=>{if(!ctl.signal.aborted&&job.value?.task_id===task){
   link.value='closed'
   await act(async()=>{job.value=await status(task);await finish(task)})
 }}).catch(e=>{if(!ctl.signal.aborted)error.value=e.message})
}
async function search(){
 clear()
 const spec={dataset_id:file.value,t:cutoff.value,hours:hours.value,channels:channels.value,idempotency_key:crypto.randomUUID().replaceAll('-','')}
 const r=await request<{task_id:string}>('/jobs',spec)
 await watchTask(r.task_id)
}
async function control(action:string){
 const id=job.value!.task_id
 await call('/api/jobs/'+id+'/'+action,ctl.signal,{})
 await watchTask(id)
}
async function init(){
 const key='m4-thread'
 const open=(thread_id:string|null)=>request<{thread_id:string;task_id:string|null}>('/session',{thread_id},true)
 const saved=sessionStorage.getItem(key)
 const info=await open(saved).catch(e=>{if(!saved)throw e;return open(null)})
 bindForecastSession(info.thread_id);sessionStorage.setItem(key,info.thread_id)
 list.value=await request<Dataset[]>('/catalog')
 const first=list.value.find(x=>x.dataset_id==='C-1'&&x.asset==='53')||list.value[0]
 if(!first)throw Error('本机没有可用的历史文件。')
 file.value=first.dataset_id
 if(info.task_id){
  const last=await status(info.task_id)
  const p=last.params as unknown as {dataset_ids:string[];t:string;channels:string;hours:number}
  file.value=p.dataset_ids[0];hours.value=p.hours;channels.value=p.channels;end.value=p.t
  await previewAt();await watchTask(info.task_id)
 }else await change()
}
async function ask(q:string){
 if(!q.trim()||!result.value)return
 const data=result.value
 reply.value=await request<Answer>('/'+data.task_id+'/ask',{query:q,frozen:data.frozen})
 data.following=reply.value.following;data.actions=reply.value.actions
 question.value=''
 if(data.following.length&&q.includes('小时')){await nextTick();locate('F1')}
}
function locate(ref:string){
 const id=reply.value?.texts.find(d=>d.doc_id===ref)?.source||ref
 if(id!=='Q')selected.value='W'+id.slice(1)
 document.getElementById('m4-'+id)?.scrollIntoView({behavior:'smooth',block:'center'})
}
async function download(){
 const id=result.value!.task_id
 const r=await fetch('/api/similarity/'+id+'/points',{headers:{'X-Thread-ID':session_id},signal:ctl.signal})
 if(!r.ok)throw Error('记录已失效，请重新检索。')
 const a=document.createElement('a');a.href=URL.createObjectURL(await r.blob());a.download='windows-'+id+'.csv';a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
onMounted(()=>act(init));onUnmounted(()=>ctl.abort())
</script>
<template>
<header class="top m4head"><div class="shell">
<h1><span><Wind/></span>风电 SCADA <i/> 运行复核台</h1>
<nav><a href="/">历史回顾</a><a href="/?mode=blind">历史盲回放</a><a class="active" href="/?mode=similarity">相似历史检索</a><a href="/?mode=evaluation">批量回测</a></nav>
</div></header>
<main class="shell m4">
<div class="m4row"><h2 class="m4title">相似历史检索</h2><small>仅限同一文件　/　十分钟采样　/　历史参考</small></div>
<section class="sheet">
<div class="m4filters">
<label>风场与机组<select v-model="file" :disabled="locked" @change="act(change)"><option v-for="d in list" :value="d.dataset_id">{{d.farm}} 场　{{d.asset}} 号机组　/　{{d.dataset_id.split('-')[1]}}.csv</option></select></label>
<label>预览截至<input type="datetime-local" step="600" v-model="end" :min="current?.first" :max="current?.last" :disabled="locked" @change="act(previewAt)"></label>
<label>圈选长度<select v-model="hours" :disabled="locked" @change="span"><option :value="6">6 小时</option><option :value="24">24 小时</option></select></label>
<label>匹配信号<select v-model="channels" :disabled="locked" @change="clear"><option value="power">仅功率</option><option value="both" :disabled="!current?.wind">功率 + 风速</option></select></label>
<button class="run" :disabled="locked||!preview||preview.power.length<n" @click="act(search)"><Search/>检索历史</button>
</div>
<template v-if="preview">
<div class="m4row"><b>拖动色块圈选功率曲线</b><small v-if="preview.power.length>=n">{{when(begin)}} 至 {{when(cutoff)}}　·　{{n}} 格</small><small v-else>可见历史不足，请调整预览截止。</small></div>
<CurvePlot :lines="[{values:preview.power,id:'Q',color:palette[0]}]" :brush="n" :offset="offset" @pick="pick"/>
<input class="m4range" type="range" aria-label="移动选区" :value="offset" min="0" :max="Math.max(0,preview.power.length-n)" :disabled="locked" @input="pick(+($event.target as HTMLInputElement).value)">
</template>
</section>
<p v-if="error" role="alert">{{error}}</p>
<div class="m4row" v-if="job&&job.status!=='completed'">
<b>{{labels[job.status]}} · {{link==='live'?'SSE 已连接':link==='fallback'?'重连中':'任务中心'}}</b>
<button v-if="running" @click="act(()=>control('cancel'))">取消任务</button>
<button v-else @click="act(()=>control(job?.status==='cancelled'?'resume':'retry'))">继续计算</button></div>
<p v-if="busy" role="status">正在核对本机数据…</p>
<template v-if="result">
<div class="m4row"><b>有效候选 {{result.counts.candidates.toLocaleString()}} 段　·　已冻结 {{result.matches.length}} 段</b>
<button @click="act(download)" :disabled="locked"><Download/>导出 CSV</button></div>
<p v-if="result.reason" class="m4note">{{result.reason}}。相似片段仅来自本文件，不拼接其他时间轴。</p>
<div class="m4main">
<div class="m4col">
<section class="sheet" id="m4-Q">
<div class="m4row"><h2><Activity/>对齐曲线</h2><div class="m4seg"><button :class="{sel:!norm}" @click="norm=false">原始尺度</button><button :class="{sel:norm}" @click="norm=true">标准化形态</button></div></div>
<div class="m4legend"><button v-for="c in [result.query,...result.matches]" @click="selected=c.evidence_id==='Q'?'':c.evidence_id"><i :style="{background:colors(c.evidence_id)}"/>{{c.evidence_id==='Q'?'查询 Q':c.evidence_id}}</button></div>
<template v-for="key in axes"><b>{{key==='power'?'功率':'风速'}} <small>{{norm?'· 每段独立标准化':key==='power'?'· 原数据尺度':'· m/s'}}</small></b>
<CurvePlot :lines="lines(key)" :normalized="norm" :selected="selected"/></template>
<small>按相对采样格对齐。深色为查询和选中片段，缺测处留空。状态不参与排名。</small>
</section>
<section class="sheet m4next" v-if="result.following.length">
<h2><History/>历史后续一小时 <small>功率 · 原数据尺度</small></h2>
<CurvePlot follow :selected="selected" :lines="result.following.map(f=>({values:f.power,id:f.source,color:colors(f.source)}))"/>
<button v-for="f in result.following" :id="'m4-'+f.evidence_id" :class="{chosen:f.source===selected}" @click="selected=f.source"><b :style="{color:colors(f.source)}">{{f.evidence_id}} · {{f.source}}</b>
<span>{{when(f.start)}} – {{when(f.end).slice(11)}}</span><span>{{f.observed}} / 6 格</span><b>{{fmt(f.power[5])}}</b></button>
<small>最后一列为 +60 分钟的实测。续段全部早于查询开始，不代表接下来的实际功率。</small>
</section>
</div>
<div class="m4col">
<section class="sheet">
<h2><Layers3/>最近邻片段 <small>综合距离从小到大</small></h2>
<div class="m4list"><button v-for="c in result.matches" :id="'m4-'+c.evidence_id" :class="{chosen:selected===c.evidence_id}" @click="selected=c.evidence_id">
<b :style="{color:colors(c.evidence_id)}">{{c.evidence_id}}</b>
<span>{{when(c.start)}} — {{when(c.end).slice(5)}}</span><strong>{{fmt(c.score)}}</strong></button></div>
<template v-if="focus">
<div class="m4compare">
<b>指标</b><b>查询 Q</b><b>{{focus.evidence_id}}</b>
<template v-for="key in axes"><span>{{key==='power'?'功率':'风速'}}范围</span><span>{{axis(result.query[key])}}</span><span>{{axis(focus[key])}}</span>
<span>均值 / 缺失</span><span>{{fmt(result.query[key].mean)}} / {{pct(result.query[key].missing)}}</span><span>{{fmt(focus[key].mean)}} / {{pct(focus[key].missing)}}</span></template>
<span>状态分布</span><span>{{states(result.query)}}</span><span>{{states(focus)}}</span>
</div>
<p v-if="!result.scope.verified" class="m4note">状态含义未核实，仅展示原码。</p>
<p class="m4source">初排第 {{focus.recall_rank}} · 距离 {{fmt(focus.distance)}}　/　DTW {{fmt(focus.dtw)}}<br>续段 {{when(focus.follow_start)}} – {{when(focus.follow_end)}}<br>{{file}} · {{result.scope.power}} {{channels==='both'?result.scope.wind:''}} · {{result.frozen.slice(0,10)}}</p>
</template>
<button class="run" v-if="!result.following.length&&focus" :disabled="locked" @click="act(()=>ask('当时接下来一小时发生了什么？'))">查看历史后续一小时 <ArrowRight/></button>
</section>
<section class="sheet m4chat">
<h2><MessageCircle/>时序复核助手 <small>本地证据</small></h2>
<div class="m4legend"><button v-for="q in ['历史上出现过类似走势吗？','为什么相似？','有哪些不同？','当时接下来一小时发生了什么？']" :disabled="locked" @click="act(()=>ask(q))">{{q}}</button></div>
<form @submit.prevent="act(()=>ask(question))"><input v-model="question" placeholder="追问当前检索结果" maxlength="200"><button :disabled="locked||!question.trim()">发送</button></form>
<template v-if="reply"><p class="m4answer">{{reply.answer}}</p><button v-for="id in reply.refs" class="ref" @click="locate(id)">{{id}}</button></template>
<ToolDetails forecast :rows="result.actions"/>
</section>
</div>
</div>
</template>
</main>
</template>
