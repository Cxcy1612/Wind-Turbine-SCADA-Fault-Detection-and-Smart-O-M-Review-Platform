<script setup lang="ts">
import {computed,ref,onMounted,onUnmounted} from 'vue'
import {Wind,Wrench,ArrowRight,Download} from 'lucide-vue-next'
import {bindForecastSession,session_id} from './data'
import {call} from './forecast'
import {monitor,applyEvent,labels,type Detail} from './jobStream'
import M5Plot from './M5Plot.vue'
import './operations.css'
const props=defineProps<{mode:string}>()
const nav:Record<string,string>={review:'智能复核 Agent',reports:'分析报告中心',traces:'Agent 执行追踪',approvals:'审批中心',orders:'复核工单',models:'模型实验中心',jobs:'异步任务中心',power:'同风速出力分析',history:'历史故障检测',blind:'短期功率预测',similarity:'相似历史检索',profiles:'机组对标',virtual:'虚拟传感器'}
type Plan={tools:string[];goal:string;skills:{name:string;when:string}[];layers:string[][];model:{used:string;error?:string;attempts:number;cost:number|null;tokens:unknown}}
type Job={task_id:string;status:string;created:number}
type Session={thread_id:string;pref:string;version:number;files:{id:string;asset:string}[];jobs:Job[]}
type Line={ref:string;label:string;asset:string;file:string;status:string;text:string;tool:string}
type Step={agent_id:string;latency_ms:number;status:string;tool:string;queue_ms:number;action:string;evidence_ids:string[];stop_reason:string;tool_call_id:string;fingerprint:string}
type Report={task:string;run:string;assets:number;scopes:unknown[];lines:Line[];details:Record<string,unknown>;plan:Plan;rule:string;limit:string;method:string;trace:Step[];missing:string[];recommendation:string;comparison:unknown}
type Draft={id:string;approval:string;task:string;binding:string;content:string;version:number;status:string;expires:number;order_id:string;order_status:string;order_version:number;audit:{action:string;created:number;detail:string}[]}
type Result<T>={result:T;tool:string;latency_ms:number;status:string}
type Metric={dataset:string;method:string;kind:string;split:string;horizon:string;choice?:string;n:number;total:number;mae:number;rmse:number;p95:number;interval:number|null;width:number|null;gain:number|null;train_ms:number|null;us:number|null;rss_mb:number}
type Study={version:string;rows:Metric[];curves:[string,string,string,number,string,number,number][]}
const abort=new AbortController(),info=ref<Session>(),busy=ref(false),error=ref(''),job=ref<Detail>(),plan=ref<Plan>(),report=ref<Report>(),link=ref('')
const drafts=ref<Draft[]>([]),filter=ref(''),note=ref(''),action=ref<Result<unknown>>(),query=ref(new URLSearchParams(location.search).has('quality')?'数据质量检查':'综合分析同风速持续偏低片段、历史相似走势和三路检测'),arch=ref('skills'),provider=ref('rule'),file=ref('C-1'),picked=ref(''),traceFilter=ref('')
const study=ref<Study>(),group=ref('time'),dataset=ref('C-1'),kind=ref('power'),horizon=ref('10'),method=ref('LightGBM')
const mode=props.mode,review=['review','reports','traces'].includes(mode)
const state:Record<string,string>={pending:'待确认',approved:'已批准',rejected:'已驳回',returned:'退回补充',open:'待复核',archived:'已归档',completed:'已完成',insufficient:'依据不足',failed:'执行失败'}
const running=computed(()=>job.value&&['running','queued'].includes(job.value.status))
const chosen=computed(()=>report.value?.lines.find(x=>x.ref===picked.value))
const traces=computed(()=>report.value?.trace.filter(x=>!traceFilter.value||x.agent_id===traceFilter.value)||[])
const orders=computed(()=>drafts.value.filter(x=>(mode!=='orders'||x.order_id)&&(!filter.value||filter.value===(mode==='orders'?x.order_status:x.status))))
const f=(n:number|null,k=1)=>n==null?'—':(n*k).toFixed(k===1?4:2)
const date=(t:number)=>new Date(t*1000).toLocaleString('zh-CN')
const token=()=>crypto.randomUUID().replaceAll('-','')
const req=<T,>(path:string,data?:object,init=false)=>call<T>('/api/review'+path,abort.signal,data,init)
async function act(fn:()=>Promise<void>){
 if(busy.value)return
 busy.value=true;error.value=''
 try{await fn()}catch(e){if(!abort.signal.aborted)error.value=(e as Error).message}finally{busy.value=false}
}
async function connect(){
 const key='scada-review-v1'
 const open=(thread_id:string|null)=>req<Session>('/session',{thread_id},true)
 const id=localStorage.getItem(key)
 const a=await open(id).catch(e=>{if(!id)throw e;return open(null)})
 localStorage.setItem(key,a.thread_id);bindForecastSession(a.thread_id);info.value=a
}
async function list(){const a=await req<Result<Draft[]>>('/orders');drafts.value=a.result;action.value=a}
async function boot(){
 await connect()
 arch.value=info.value!.pref||'skills'
 if(mode==='models'){study.value=await req<Study>('/models');return}
 if(!review){await list();return}
 const task=location.hash.slice(1)||info.value!.jobs[0]?.task_id
 if(task)await watch(task)
}
let stream:AbortController|undefined
async function watch(id:string){
 stream?.abort();stream=new AbortController()
 const signal=stream.signal
 report.value=undefined;traceFilter.value='';picked.value=''
 const status=()=>call<Detail>('/api/jobs/'+id,signal)
 job.value=await status()
 plan.value=(job.value.params as unknown as {plan:Plan}).plan
 const finish=async()=>{
  if(signal.aborted)return
  job.value=await status()
  if(job.value.status==='completed'){
   const r=await call<Report>('/api/review/reports/'+id,signal)
   if(!signal.aborted){report.value=r;plan.value=r.plan;picked.value=r.lines[0]?.ref||''}
  }
  link.value=''
  await connect()
 }
 if(!running.value){await finish();return}
 void monitor(id,{signal,state:s=>link.value=s,receive:e=>{if(job.value&&!signal.aborted)job.value=applyEvent(job.value,e)},
 poll:async()=>{job.value=await status();return !running.value},terminal:()=>!running.value})
 .then(finish).catch(e=>{if(!signal.aborted)error.value=e.message})
}
async function submit(){
 const r=await req<{task_id:string;plan:Plan}>('/jobs',{dataset_id:file.value,query:query.value,architecture:arch.value,provider:provider.value,key:token()})
 plan.value=r.plan
 history.replaceState(null,'','#'+r.task_id)
 await watch(r.task_id)
}
async function control(op:string){
 stream?.abort()
 const id=job.value!.task_id
 await call('/api/jobs/'+id+'/'+op,abort.signal,{})
 await watch(id)
}
async function pref(){
 const r=await req<{version:number}>('/preference',{mode:arch.value,version:info.value!.version,confirmed:true})
 info.value!.version=r.version;info.value!.pref=arch.value
}
async function draft(){
 if(!confirm('明确申请本地人工复核？仅创建待确认草稿。'))return
 const key='application-'+report.value!.task
 const id=sessionStorage.getItem(key)||token()
 sessionStorage.setItem(key,id)
 action.value=await req<Result<Draft>>('/draft',{task:report.value!.task,key:id,note:note.value,confirmed:true})
 sessionStorage.removeItem(key)
}
async function decide(r:Draft,a:string){
 if(!confirm('确认操作 '+r.id.slice(0,8)+'？仅保存本地记录，不会向现场派工。'))return
 const result=await req<Result<Draft>>('/orders/'+r.id+(a==='archive'?'/archive':'/decision'),
 a==='archive'?{version:r.order_version,confirmed:true}:{approval:r.approval,version:r.version,action:a,note:note.value,confirmed:true,binding:r.binding})
 await list();action.value=result;note.value=''
}
function download(blob:Blob,name:string){
 const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)
}
async function save(ext:string){
 const name=report.value!.task
 const r=await fetch('/api/review/reports/'+name+'/'+ext,{headers:{'X-Thread-ID':session_id}})
 if(!r.ok)throw Error('导出失败')
 download(await r.blob(),name+'.'+ext)
}
const power=computed(()=>report.value?.lines.filter(x=>x.tool==='analyze_power_gap'&&x.status==='completed')||[])
function count(x:Line){return (report.value!.details[x.ref] as {windows:unknown[]}).windows.length}
const high=computed(()=>Math.max(1,...power.value.map(count)))
const metrics=computed(()=>study.value?.rows.filter(x=>x.dataset===dataset.value&&x.kind===kind.value&&x.split===group.value&&x.horizon===horizon.value)||[])
const series=(name:string)=>study.value!.curves.filter(x=>x[0]===dataset.value&&x[1]===group.value&&x[2]===name&&String(x[3])===horizon.value)
const chart=computed(()=>[{label:'实测',color:'#184b76',y:series(method.value).map(x=>x[5])},{label:'沿用当前值',color:'#008273',y:series('Persistence').map(x=>x[6])},{label:method.value,color:'#cb611e',y:series(method.value).map(x=>x[6]),dash:true}])
function csv(){
 const keys=Object.keys(metrics.value[0]) as (keyof Metric)[]
 download(new Blob(['\ufeff'+[keys.join(','),...metrics.value.map(r=>keys.map(k=>r[k]).join(','))].join('\n')]),'metrics.csv')
}
onMounted(()=>act(boot))
onUnmounted(()=>{abort.abort();stream?.abort()})
</script>
<template>
<header class="top"><div class="shell"><h1><span><Wind/></span>风电 SCADA <i/> 运行复核台</h1><a href="/" class="op-home">返回工作台</a></div></header>
<div class="shell operations">
<aside><a v-for="(label,k) in nav" :class="{active:k===mode}" :href="'/?mode='+k">{{label}}</a><a href="/?mode=review&quality=1">数据质量分析</a></aside>
<main><div class="orow"><h2>{{nav[mode]}}</h2><small>本机历史记录 · 人工最终判断</small></div>
<p v-if="error" class="warning" role="alert">{{error}}</p><p v-if="busy">正在读取本地证据…</p>
<section v-if="mode==='review'" class="sheet">
<div class="orow">
<select v-model="file"><option v-for="d in info?.files" :value="d.id">{{d.id}}　/　{{d.asset}} 号机组</option></select>
<select v-model="arch" :disabled="!info||busy"><option value="skills">单 Agent + Skills</option><option value="single">单 Agent</option><option value="multi">多 Agent 协作</option></select>
<select v-model="provider"><option value="rule">本地规则</option><option value="mock">Mock</option><option value="deepseek">DeepSeek（需服务端启用）</option></select>
<button @click="act(pref)">{{info?.pref===arch?'偏好已保存':'确认保存偏好'}}</button></div>
<textarea v-model="query" maxlength="320" rows="2" aria-label="分析需求"/>
<div class="orow"><button @click="query='分析C风场全部机组，筛选持续偏低时段，查相似走势与三路检测'">C 场综合分析</button><button @click="query='过去一小时温差与功率波动'">测点配对</button><button @click="query='质量检查与知识解释重构误差'">数据质量与知识</button>
<button class="primary" :disabled="running||busy||!info" @click="act(submit)">开始复核 <ArrowRight/></button></div></section>
<template v-if="review">
<section v-if="info?.jobs.length" class="sheet orow">
历史任务<select :value="job?.task_id" @change="act(()=>watch(($event.target as HTMLSelectElement).value))"><option v-for="j in info.jobs" :value="j.task_id">{{date(j.created)}} · {{j.task_id.slice(0,8)}} · {{j.status}}</option></select></section>
<section v-if="job" class="sheet"><div class="orow"><b>{{labels[job.status]}} · {{job.counts.completed}} / {{job.total}} 份　{{link}}</b><progress :value="job.progress" max="1"/>
<button v-if="running" @click="act(()=>control('cancel'))">取消</button><button v-if="job.status==='cancelled'" @click="act(()=>control('resume'))">恢复</button><button v-if="['failed','partial'].includes(job.status)" @click="act(()=>control('retry'))">重试</button></div>
<template v-if="plan"><p>{{plan.goal}}</p><small>{{plan.model.used}} · {{plan.model.error||'历史复核'}} · API {{plan.model.attempts}} 次</small>
<div v-for="(l,i) in plan.layers" class="orow"><b>步骤 {{i+1}}</b><code v-for="n in l"><Wrench/> {{n}}</code></div>
<details><summary>按需技能与计划</summary><pre>{{plan}}</pre></details></template>
<p v-if="running">{{job.events.at(-1)?.message}}</p></section>
<template v-if="report">
<section class="sheet" v-if="mode!=='traces'">
<div class="orow"><h3>复核报告</h3><b>{{report.assets}} 台 · 受限 {{report.missing.length}} 项</b>
<button v-for="ext in ['html','pdf','csv']" @click="act(()=>save(ext))"><Download/>{{ext.toUpperCase()}}</button></div>
<p>{{report.rule}}</p><p>{{report.limit}}</p>
<div v-if="power.length" class="obars"><strong>持续偏低段数</strong><button v-for="x in power" @click="picked=x.ref">{{x.file}}<i :style="{width:65*count(x)/high+'%'}"/>{{count(x)}}</button></div>
<details v-if="report.comparison"><summary>共同工况</summary><pre>{{report.comparison}}</pre></details>
<div class="otable"><table><thead><tr><th>文件 / 机组</th><th>证据</th><th>可核验观察</th></tr></thead><tbody>
<tr v-for="x in report.lines" :class="{chosen:picked===x.ref}" @click="picked=x.ref"><td>{{x.file}} / {{x.asset}}</td><td><button>{{x.label}}</button></td><td>{{x.text}}</td></tr></tbody></table></div>
<details v-if="chosen" open><summary>{{chosen.ref}} · 证据定位</summary><pre>{{report.details[chosen.ref]}}</pre></details>
<p>{{report.method}} · {{report.recommendation}}</p>
<div class="orow" v-if="report.lines.length"><input v-model="note" placeholder="申请说明（可选）" maxlength="200"><button @click="act(draft)">申请人工复核</button><a href="/?mode=approvals">前往审批中心</a></div>
</section>
<section class="sheet"><div class="orow"><h3>执行追踪 · Main → 工具</h3><select v-model="traceFilter"><option value="">所有执行角色</option><option v-for="id in new Set(report.trace.map(x=>x.agent_id))">{{id}}</option></select></div>
<small>任务 {{report.task}} / 主运行 {{report.run}}</small>
<p>模型 {{report.plan.model.used}} · 请求 {{report.plan.model.attempts}} · Token {{report.plan.model.tokens??'未计量'}} · 费用 {{report.plan.model.cost??'未计价'}}</p>
<div class="otrace"><details v-for="t in traces"><summary><Wrench/> {{t.agent_id}} · {{t.action}} / {{t.tool}}　{{state[t.status]||t.status}}　{{t.latency_ms.toFixed(1)}} ms</summary>
<p>{{t.evidence_ids.join(' · ')}}</p><pre>{{t}}</pre></details></div></section>
</template></template>
<section v-if="action" class="sheet"><Wrench/> {{action.tool}} · {{action.status}} · {{action.latency_ms.toFixed(2)}} ms</section>
<template v-if="mode==='approvals'||mode==='orders'">
<section class="sheet orow"><select v-model="filter"><option value="">所有状态</option><option v-for="s in mode==='orders'?['open','archived']:['pending','returned','approved','rejected']" :value="s">{{state[s]}}</option></select>
<button @click="act(list)">刷新</button>仅限本机复核，不代表实际派工。<input v-model="note" maxlength="200" placeholder="补充说明或审批意见"></section>
<p v-if="!orders.length">当前没有匹配记录。</p>
<section class="sheet" v-for="r in orders"><h3>{{state[mode==='orders'?r.order_status:r.status]}} · {{r.order_id||r.id}}</h3>
<p>申请 {{r.id}} / 版本 {{r.version}} / {{r.content||'未附加说明'}}</p>
<a :href="'/?mode=reports#'+r.task">查看报告与证据 ↗</a>
<p>审批 {{r.approval}}　有效期至 {{date(r.expires)}}</p>
<div class="orow" v-if="['pending','returned'].includes(r.status)">
<button @click="act(()=>decide(r,'revise'))">补充并重新送审</button>
<template v-if="r.status==='pending'"><button @click="act(()=>decide(r,'return'))">退回补充</button><button @click="act(()=>decide(r,'reject'))">驳回</button><button class="primary" @click="act(()=>decide(r,'approve'))">确认批准并创建本地工单</button></template></div>
<button v-if="mode==='orders'&&r.order_status==='open'" @click="act(()=>decide(r,'archive'))">归档本地记录</button>
<details><summary>审核记录</summary><p v-for="a in r.audit">{{date(a.created)}}　{{a.action}} · {{a.detail}}</p></details></section>
</template>
<template v-if="mode==='models'&&study">
<section class="sheet" v-if="study.rows.length"><div class="orow">
<select v-model="group" @change="dataset='C-1'"><option value="time">文件内时间留出</option><option value="unseen">未见机组 · 34 → 53</option></select>
<select v-model="dataset"><option v-for="d in new Set(study.rows.filter(x=>x.split===group).map(x=>x.dataset))">{{d}}</option></select>
<select v-model="kind" @change="horizon=kind==='power'?'10':'24h'"><option value="power">功率</option><option value="temperature">虚拟温度</option></select>
<select v-model="horizon"><option v-for="s in kind==='power'?['10','30','60']:['散点','1h','24h','整通道']">{{s}}</option></select>
<button @click="csv">导出指标 CSV</button></div>
<p>实验版本 {{study.version.slice(0,14)}} · 功率为原尺度，温度为 °C。改善分别相对持久性与训练中位数。</p>
<template v-if="kind==='power'"><select v-model="method"><option v-for="m in metrics">{{m.method}}</option></select>
<M5Plot :tracks="chart" :ticks="series(method).map((_,i)=>String(i+1))" unit="共同起点序号 · 离散预测连线仅示意"/></template>
<div class="otable"><table><thead><tr><th v-for="t in ['方法','共同 / 候选','MAE','RMSE','P95','改善 %','区间覆盖 %','宽度','训练 ms','推理 μs','RSS MB']">{{t}}</th></tr></thead><tbody>
<tr v-for="m in metrics"><td>{{m.method}} {{m.choice}}</td><td>{{m.n}} / {{m.total}}</td><td>{{f(m.mae)}}</td><td>{{f(m.rmse)}}</td><td>{{f(m.p95)}}</td><td>{{f(m.gain,100)}}</td><td>{{f(m.interval,100)}}</td><td>{{f(m.width)}}</td><td>{{f(m.train_ms)}}</td><td>{{f(m.us)}}</td><td>{{f(m.rss_mb)}}</td></tr></tbody></table></div>
<p>— 表示旧实验未记录。未见机组页的旧 Ridge 和相似检索为该文件本地参照，不计入迁移模型。</p></section>
<p v-else>尚未生成实验结果，请先运行本地 M8 实验。</p></template>
</main></div>
</template>
