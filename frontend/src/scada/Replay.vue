<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {Wind,ArrowLeft,ArrowRight,ArrowLeftFromLine,ChartSpline,Clock3,Eye,LockKeyhole,Database,RefreshCw,Download,MessageCircle,Layers3,ChevronLeft,ChevronRight,Activity,CheckCircle2} from 'lucide-vue-next'
import {when,toTime,session_id,num} from './data'
import {applyEvent,monitor,labels,type Detail,type Link} from './jobStream'
import {entry,fmt,pct,connect,call,type Mode,type Dataset,type Choice,type Frozen,type Reveal,type Report} from './forecast'
import ForecastChart from './ForecastChart.vue'
import ToolDetails from './ToolDetails.vue'
import './replay.css'

const props=defineProps<{mode:Mode}>()
const blind=props.mode==='blind'
const catalog=ref<Dataset[]>([]), file=ref(''), job=ref<Detail>(), link=ref<Link>('closed')
const choice=ref<Choice>(),prediction=ref<Frozen>(),reveal=ref<Reveal>(),report=ref<Report>()
const busy=ref(false),error=ref(''),answer=ref(''),draft=ref(''),revision=ref(0),scale=ref<'assets'|'files'>('assets')
const horizon=ref(10),current=computed(()=>catalog.value.find(o=>o.dataset_id===file.value))
const t=computed(()=>choice.value?.history.t),running=computed(()=>['queued','running'].includes(job.value?.status||''))
const inactive=computed(()=>running.value||busy.value)
const activeKey=()=> 'forecast-job:'+session_id
const minutes=(a:string,b:string)=>Math.round((Date.parse(b+'Z')-Date.parse(a+'Z'))/600000)
const slider=computed(()=>current.value && draft.value ? minutes(current.value.start,draft.value) : 0)
const limit=computed(()=>current.value?minutes(current.value.start,current.value.last):0)
function rmseWins(h:number){
  const vs=report.value?.assets.filter(a=>a.horizon===h&&a.ridge_rmse!=null&&a.baseline_rmse!=null)??[]
  return vs.filter(a=>a.ridge_rmse!<a.baseline_rmse!).length+' / '+vs.length
}
const rows=computed(()=>report.value?.[scale.value].filter(r=>r.horizon===horizon.value)||[])
let transport:AbortController|undefined
const lifecycle=new AbortController()
const get=<T>(path:string,body?:object)=>call<T>(entry+path,lifecycle.signal,body)
function clearResult(){
  answer.value='';prediction.value=undefined;reveal.value=undefined;choice.value=undefined
}
async function act(fn:()=>Promise<void>){
  if(busy.value)return
  error.value='';busy.value=true
  try{await fn()}catch(e){if(!lifecycle.signal.aborted)error.value=(e as Error).message}
  finally{busy.value=false}
}
async function boot(){
  const s=await connect(props.mode,lifecycle.signal)
  revision.value=s.revision
  catalog.value=(await get<{items:Dataset[]}>('/catalog')).items
  const first=catalog.value.find(o=>o.dataset_id==='C-1'&&o.asset_id==='53'&&!o.reason)||
    catalog.value.find(o=>o.farm_id==='C'&&!o.reason)||catalog.value.find(o=>!o.reason)
  if(!first)throw Error('本机没有已核验功率和时间轴的文件。')
  file.value=first.dataset_id
  const saved=sessionStorage.getItem(activeKey())
  if(saved)await attach(saved,true)
  else if(blind)await submit()
}
async function submit(){
  transport?.abort();clearResult();job.value=undefined;report.value=undefined;draft.value=''
  const r=await get<{task_id:string}>('/jobs',{dataset_id:blind?file.value:null,idempotency_key:crypto.randomUUID().replaceAll('-','')})
  sessionStorage.setItem(activeKey(),r.task_id)
  await attach(r.task_id,false)
}
const status=(id:string,signal:AbortSignal)=>call<Detail>('/api/jobs/'+id,signal)
async function attach(id:string,restore:boolean){
  transport?.abort()
  const ctl=transport=new AbortController(),signal=ctl.signal
  const snapshot=await status(id,signal)
  if(signal.aborted)return
  job.value=snapshot
  if(blind)file.value=snapshot.files[0].dataset_id
  if(!running.value){await done(restore);return}
  void monitor(id,{signal,state:s=>link.value=s,
    receive:e=>{if(!signal.aborted&&job.value)job.value=applyEvent(job.value,e)},
    poll:async()=>{
      const d=await status(id,signal)
      if(!signal.aborted&&job.value&&d.revision>=job.value.revision)job.value=d
      return !running.value
    },terminal:()=>!running.value
  }).then(async()=>{
    if(signal.aborted)return
    link.value='closed'
    const d=await status(id,signal)
    if(signal.aborted)return
    job.value=d
    // SSE 终态比 HTTP 初始快照先到也只装载这一次，切换前先撤销旧订阅。
    await act(()=>done(false))
  }).catch(e=>{if(!signal.aborted)error.value=e.message})
}
async function done(restore:boolean){
  if(!job.value||!['completed','partial'].includes(job.value.status))return
  if(!blind){
    report.value=await get<Report>('/batches/'+job.value.task_id)
    return
  }
  if(restore){
    const s=await get<{revision:number;selected:boolean}>('/session',{mode:props.mode,thread_id:session_id})
    revision.value=s.revision
    if(s.selected){
      const old=await get<Choice>('/current')
      if(old.task_id===job.value.task_id){
        choice.value=old; draft.value=old.history.t
        if(old.forecast_id)prediction.value=await get<Frozen>('/records/'+old.forecast_id)
        return
      }
    }
  }
  await selectTime(current.value!.evaluation_start)
}
async function control(action:string){
  transport?.abort()
  const id=job.value!.task_id
  await call('/api/jobs/'+id+'/'+action,lifecycle.signal,{})
  await attach(id,false)
}
async function selectTime(target:string){
  clearResult(); draft.value=target
  const r=await get<Choice>('/window',{task_id:job.value!.task_id,dataset_id:file.value,t:target,revision:revision.value})
  choice.value=r;draft.value=r.history.t;revision.value=r.revision
}
function inputTime(e:Event){
  const v=(e.target as HTMLInputElement).value
  if(v)void act(()=>selectTime(v))
}
function shift(n:number){if(t.value)void act(()=>selectTime(toTime(t.value!,n)))}
function slide(e:Event){
  const selected=toTime(current.value!.start,Number((e.target as HTMLInputElement).value)*10)
  if(selected!==draft.value){draft.value=selected;clearResult()}
}
async function predict(){
  prediction.value=await get<Frozen>('/freeze',{revision:revision.value})
}
const record=()=>'/records/'+prediction.value!.forecast_id
async function unlock(){
  const r=await get<Reveal>(record()+'/reveal',{revision:revision.value,confirm:true})
  if(r.forecast_id===prediction.value?.forecast_id){reveal.value=r;answer.value=''}
}
async function ask(intent:string){
  const r=await get<{answer:string}>(blind?record()+'/ask':'/batches/'+job.value!.task_id+'/ask',
    blind?{intent,revision:revision.value}:undefined)
  answer.value=r.answer
}
async function download(csv:boolean){
  const path=entry+'/batches/'+job.value!.task_id+(csv?'/points':'')
  const r=await fetch(path,{headers:{'X-Thread-ID':session_id},cache:'no-store',signal:lifecycle.signal})
  if(!r.ok)throw Error('无法导出，请检查文件版本及任务归属。')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(await r.blob());a.download=job.value!.task_id+(csv?'.csv':'.json');a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}
function back(){sessionStorage.setItem('scada-view','analysis')}
onMounted(()=>void act(boot))
onUnmounted(()=>{lifecycle.abort();transport?.abort()})
</script>
<template>
<header class="top m3nav"><div class="shell">
  <h1><span><Wind/></span>风电 SCADA <i/> 运行复核台</h1>
  <nav><a href="/" @click="back"><ArrowLeft/>历史回顾</a>
    <a href="/?mode=blind" :class="{active:blind}"><Clock3/>历史盲回放</a>
    <a href="/?mode=similarity"><ChartSpline/>相似历史检索</a>
    <a href="/?mode=evaluation" :class="{active:!blind}"><Layers3/>批量回测</a>
  </nav>
  <span class="storage"><Database/>本地 SCADA<i/></span>
</div></header>
<main class="shell m3">
<div class="m3title">
  <div><h2>{{blind?'短时功率预测':'持久性与 Ridge 对照'}}</h2>
    <p>{{blind?'仅使用截止格及以前的已测功率。按十分钟格完成后可见，现场采集延迟未知。':'独立评分环境 · 按文件滚动回测，不跨文件拼接时间轴。'}}</p></div>
  <span class="m3pill" v-if="blind"><component :is="reveal?Eye:LockKeyhole"/>{{reveal?'已揭晓实测':prediction?'预测已冻结':'未来实测已锁定'}}</span>
  <button v-else class="m3go" :disabled="inactive" @click="act(submit)"><ChartSpline/>运行全部合格文件</button>
</div>
<div v-if="error" role="alert" class="m3error">{{error}} <button @click="act(submit)" v-if="current && !inactive">重新创建任务</button></div>
<div class="sheet m3filter" v-if="blind && current">
  <label>回放文件<select aria-label="回放文件" v-model="file" :disabled="inactive" @change="act(submit)">
    <option v-for="d in catalog" :key="d.dataset_id" :value="d.dataset_id" :disabled="!!d.reason">{{d.farm_id}} 场　{{d.asset_id}} 号机组　/　{{d.dataset_id.split('-')[1]}}.csv</option>
  </select></label>
  <label>截止时刻 T<input type="datetime-local" aria-label="截止时刻" :value="draft" :min="current.start" :max="current.last" step="600"
    :disabled="inactive || job?.status!=='completed'" @change="inputTime"/></label>
  <div class="m3range">
    <button aria-label="前移十分钟" :disabled="inactive||!t||slider<=0" @click="shift(-10)"><ChevronLeft/></button>
    <input aria-label="回放游标" type="range" :min="0" :max="limit" :value="slider" :disabled="inactive||!draft"
      @input="slide" @change="act(()=>selectTime(draft))"/>
    <button aria-label="后移十分钟" :disabled="inactive||!t||slider>=limit" @click="shift(10)"><ChevronRight/></button>
  </div>
  <button class="mini" :disabled="inactive||job?.status!=='completed'" @click="act(()=>selectTime(current!.evaluation_start))"><ArrowLeftFromLine/>评估起点</button>
</div>
<section class="sheet m3task" v-if="job && (job.status!=='completed'||!blind)">
  <b>{{blind?'准备时间格与权重':'按文件回测'}} · {{labels[job.status]}}</b>
  <progress :max="job.total" :value="job.counts.completed+job.counts.failed"/>
  <span>{{job.counts.completed}} / {{job.total}} 份　失败 {{job.counts.failed}}　复用 {{job.cache_hits}}</span>
  <small v-if="running">{{link==='live'?'SSE 已连接':link==='fallback'?'正在重连':'同步中'}}</small>
  <button v-if="running" :disabled="busy" @click="act(()=>control('cancel'))">取消任务</button>
  <button v-if="job.status==='cancelled'" :disabled="busy" @click="act(()=>control('resume'))">继续计算</button>
  <button v-if="job.counts.failed" :disabled="inactive" @click="act(()=>control('retry'))">重试失败项</button>
</section>
<div v-if="busy" role="status" class="m3loading"><RefreshCw class="spin"/>正在核对本机记录…</div>
<template v-if="blind && choice">
<div class="m3layout">
  <div class="m3panel">
    <section class="sheet">
      <div class="m3line"><h2><Activity/>功率轨迹 <small>原数据尺度</small></h2>
        <div class="m3legend"><span>● 历史</span><span>□ 持久性</span><span>◆ Ridge</span><span v-if="reveal">● 实测</span></div>
      </div>
      <ForecastChart :key="choice.revision" :history="choice.history" :prediction="prediction" :reveal="reveal"/>
      <small>左侧按十分钟格显示，缺测处留空。右侧三个独立时距等距排列。功率读数不代表电量。</small>
    </section>
    <section class="sheet">
      <div class="m3line"><h2><ChartSpline/>{{reveal?'实测与绝对误差':'逐点预测'}}</h2><small>{{reveal?'原预测保持冻结':'揭晓前不读取目标实测'}}</small></div>
      <div class="m3table point-table"><table><thead><tr><th>时距</th><th>目标时刻</th><th>持久性</th><th>Ridge</th><template v-if="reveal"><th>实测</th><th>基线误差</th><th>模型误差</th></template></tr></thead>
      <tbody><tr v-for="(h,i) in [10,30,60]" :key="h"><td>+{{h}} 分</td><td>{{when(toTime(choice.history.t,h)).slice(5)}}</td>
        <td data-label="持久性">{{fmt(prediction?.points[i].baseline)}}</td><td data-label="Ridge">{{fmt(prediction?.points[i].ridge)}}</td>
        <template v-if="reveal"><td data-label="实测">{{fmt(reveal.scores[i].actual)}}</td><td data-label="基线误差">{{fmt(reveal.scores[i].baseline_ae)}}</td><td data-label="模型误差">{{fmt(reveal.scores[i].ridge_ae)}}</td></template>
      </tr></tbody></table></div>
      <template v-for="pt in prediction?.points"><p v-if="pt.reason" class="m3warn">+{{pt.horizon}} 分钟仅持久性可用 · {{pt.reason}}</p></template>
      <template v-for="item in reveal?.scores"><p class="m3warn" v-if="item.reason">{{when(item.target)}}　{{item.reason}}，无法评分</p></template>
    </section>
  </div>
  <div class="m3panel">
    <section class="sheet m3steps">
      <h2><Clock3/>当前回放</h2>
      <div class="m3current"><span>T 时刻功率</span><strong>{{fmt(choice.history.values.at(-1))}}</strong><small>{{when(t!)}}　·　{{choice.scope.power}}</small></div>
      <dl><dt>有效历史</dt><dd>{{choice.history.observed}} / 144 格</dd><dt>文件编号</dt><dd>{{choice.scope.dataset_id}}</dd>
      <template v-if="prediction"><dt>训练截止</dt><dd>{{prediction.train_cutoff?when(prediction.train_cutoff):'模型尚不可用'}}</dd>
      <dt>模型版本</dt><dd>{{prediction.model_version?.slice(0,12)||'—'}}</dd><dt>校准产物</dt><dd>未参与预测</dd>
      <dt>冻结编号</dt><dd :title="prediction.forecast_id">{{prediction.forecast_id.slice(0,12)}}</dd></template></dl>
      <p v-if="choice.history.values.at(-1)==null" class="m3warn">当前格功率无效，请手动选择其他起点。</p>
      <button class="m3go" v-if="!prediction" :disabled="busy||choice.history.values.at(-1)==null" @click="act(predict)">预测未来一小时 <ArrowRight/></button>
      <button class="m3go" v-else-if="!reveal" :disabled="busy" @click="act(unlock)"><Eye/>揭晓实测</button>
      <span v-else class="m3pill"><CheckCircle2/>已核对目标采样格</span>
      <small>每次变更起点都会清除当前对照。刷新后仅恢复冻结预测。</small>
    </section>
    <section class="sheet m3help">
      <h2><MessageCircle/>复核助手 <small>本地证据</small></h2>
      <p v-if="!prediction">预测后可核对输入依据。当前模式不访问故障档案或完整回测。</p>
      <template v-else>
        <button :disabled="busy" @click="act(()=>ask('method'))">预测依据是什么？</button>
        <button :disabled="busy" @click="act(()=>ask('forecast'))">三个时距预测多少？</button>
        <button v-if="reveal" :disabled="busy" @click="act(()=>ask('score'))">复核误差</button>
        <p v-if="answer" class="m3reply">{{answer}}</p>
        <ToolDetails forecast :rows="[...prediction.trace.actions,...(reveal?.trace.actions||[])]"/>
      </template>
    </section>
  </div>
</div>
</template>
<section class="sheet" v-if="!blind&&!report&&!job"><h2><Layers3/>独立批量评分</h2>
  <p>本地目录有 {{catalog.filter(d=>!d.reason).length}} 份可用文件。每份文件独立训练，在评估段逐格滚动。统计时保留末尾、缺口和历史不足的起点。</p>
  <p>模型只用历史功率。相同起点比较绝对误差，跨机组只汇总无量纲改善。此页面可以查看评估段实测。</p></section>
<template v-if="report && !blind">
  <div class="m3cards"><section class="sheet" v-for="r in report.overall" :key="r.horizon"><h2>{{r.horizon}} 分钟 <small>MAE · {{r.verdict}}</small></h2>
    <strong>{{pct(r.macro)}}</strong><p>共同可评分 {{num(r.common)}} / {{num(r.candidates)}}　·　机组 {{r.included}} / {{r.assets}}</p>
    <p>Ridge 的 RMSE 更低　<b>{{rmseWins(r.horizon)}} 台</b></p></section></div>
  <section class="sheet">
    <div class="m3line"><h2>同起点功率误差</h2><div class="m3actions">
      <button :disabled="busy" @click="act(()=>download(true))"><Download/>逐点 CSV</button>
      <button :disabled="busy" @click="act(()=>download(false))">汇总 JSON</button>
    </div></div>
    <p>同机组先合并有效误差。改善率为 1 − Ridge MAE / 持久性 MAE，正值支持模型。基线为零不计算比例。不同机组仅对改善率等权平均。</p>
    <div class="m3actions"><select v-model="scale" aria-label="汇总层级"><option value="assets">按机组</option><option value="files">按文件</option></select>
      <select v-model="horizon" aria-label="时距"><option v-for="h in [10,30,60]" :value="h">{{h}} 分钟</option></select>
      <span v-for="f in report.farms.filter(x=>x.horizon===horizon)">{{f.farm_id}} 场 {{pct(f.macro)}}</span>
    </div>
    <div class="m3table"><table><thead><tr><th>风场 / 机组</th><th>共同 / 候选</th><th>覆盖率</th><th>持久性 MAE</th><th>Ridge MAE</th><th>持久性 RMSE</th><th>Ridge RMSE</th><th>MAE 改善率</th><th>MAE 结论</th></tr></thead>
      <tbody><tr v-for="r in rows" :key="r.dataset_id||r.farm_id+r.asset_id"><td>{{r.farm_id}} / {{r.asset_id}} {{r.dataset_id}}</td><td>{{r.common}} / {{r.candidates}}</td><td>{{pct(r.coverage)}}</td>
        <td>{{fmt(r.baseline_mae)}}</td><td>{{fmt(r.ridge_mae)}}</td><td>{{fmt(r.baseline_rmse)}}</td><td>{{fmt(r.ridge_rmse)}}</td><td>{{pct(r.improvement)}}</td><td>{{r.verdict}}</td></tr></tbody></table></div>
    <button class="mini" :disabled="busy" @click="act(()=>ask('batch'))"><MessageCircle/>请助手复核评分</button>
    <p v-if="answer" class="m3reply">{{answer}}</p><ToolDetails forecast :rows="report.trace.actions"/>
  </section>
</template>
</main>
</template>
