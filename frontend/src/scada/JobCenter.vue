<script setup lang="ts">
import {ref,computed,onMounted,onUnmounted} from 'vue'
import {Activity,ChevronRight,Play,FileStack,RotateCw,Square,History,Clock3,Layers3,ListChecks,ArrowUpRight,Database,Users} from 'lucide-vue-next'
import {session_id,userRef,num,percent,type Dataset,type Listing} from './data'
import {friendly} from '../api'
import './jobs.css'

const props=defineProps<{listing:Listing;current?:Dataset;start:string;end:string}>()
const emit=defineEmits<{inspect:[id:string,start:string,end:string]}>()
import {applyEvent,labels,monitor,cursorKey,pollingOnly,type Job,type Detail,type Link} from './jobStream'
interface Value {scope:{dataset_id:string;asset_id:string;start:string;end:string;rules:Record<string,number>;reference_start:string|null}
  relative_gap:number|null;coverage:number|null;windows:number;reason_codes:string[];counts:{comparable:number}}
interface Results {task_id:string;revision:number;items:Value[];stale:{dataset_id:string;reason:string}[];comparable_files:number}
const running=(job:Job)=>job.status==='queued'||job.status==='running'
const stamp=(t:number|null)=>t?new Date(t*1000).toLocaleString('zh-CN',{hour12:false}):'尚未开始'
const duration=(ms:number|null)=>ms===null?'—':ms<1000?Math.round(ms)+' ms':(ms/1000).toFixed(1)+' s'
const percentDone=(job:Job)=>Math.round(job.progress*100)+'%'
const list=ref<Job[]>([]), job=ref<Detail>(), results=ref<Results>()
const selected=ref(sessionStorage.getItem('scada-job')||''),busy=ref(false),loading=ref(true)
const error=ref(''),mode=ref('farms'),slots=ref(0),health=ref(true),only=ref('all')
const farms=computed(()=>props.listing.farms.filter(f=>f.scanned>0))
const chosen=ref(farms.value.filter(f=>f.status_verified).map(f=>f.farm_id))
const files=ref<string[]>(props.current?[props.current.dataset_id]:[])
const size=computed(()=>mode.value==='farms'?props.listing.datasets.filter(d=>chosen.value.includes(d.farm_id)).length:
  mode.value==='files'?files.value.length:props.current?1:0)
const values=computed(()=>new Map(results.value?.items.map(x=>[x.scope.dataset_id,x])))
const stale=computed(()=>new Set(results.value?.stale.map(x=>x.dataset_id)))
const assets=computed(()=>new Map(props.listing.datasets.map(d=>[d.dataset_id,d.asset_id])))
const filtered=computed(()=>job.value?.files.filter(f=>only.value==='all'||f.status===only.value)||[])
const explain:Record<string,string>={TOOL_TIMEOUT:'计算超时，可重试',TIME_BUDGET:'任务时间用尽',INVALID_OUTPUT:'结果未通过校验',FILE_FAILED:'计算失败，可重试',INVALID_RANGE:'时间范围无效',MISSING_RAW:'文件缺失',SOURCE_CHANGED:'数据已变更'}
const controller=new AbortController()
let tick=0,lastPayload='',requestKey='', subscription:AbortController|undefined
const link=ref<Link>('connecting'),notice=ref('')
const names:Record<Link,string>={connecting:'连接中',live:'SSE 实时推送',offline:'网络已断开 · 等待自动重连',
  fallback:'连接中断 · 轮询中，自动重连',syncing:'同步进度',poll:'轮询对照',closed:'推送已结束',denied:'会话失效，请刷新'}
const calculating=computed(()=>job.value?.files.filter(f=>f.status==='running').map(f=>f.dataset_id).join('、'))
const log=computed(()=>job.value?.events.filter(e=>e.action!=='progress').slice(0,12))
const bookmark='scada-last:'+userRef
const previous=ref('')
try{previous.value=localStorage.getItem(bookmark)||''}catch{/* 隐私模式不影响当前页 */}
function remember(){
  if(!selected.value)return
  try{
    localStorage.setItem(bookmark,JSON.stringify({thread:session_id,id:selected.value,
      cursor:sessionStorage.getItem(cursorKey(selected.value))||'0'}))
  }catch{/* 浏览器禁止持久存储时仍可在当前页工作 */}
}
function reopen(){
  // 只保存定位符。重新进入仍由 initSession 和服务端重新检查凭据、线程和任务。
  const {thread,id,cursor}=JSON.parse(previous.value)
  sessionStorage.setItem('scada-thread',thread)
  sessionStorage.setItem('scada-job',id)
  sessionStorage.setItem('scada-cursor:'+thread+':'+id,cursor)
  location.reload()
}
async function call<T>(path:string,body?:object,signal=controller.signal):Promise<T>{
  const r=await fetch('/api/jobs'+path,{method:body?'POST':'GET',signal,
    headers:{'X-Thread-ID':session_id,'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined})
  const data=await r.json()
  if(!r.ok)throw new Error(data.detail||'任务请求失败，请刷新。')
  return data
}
function select(id:string){
  selected.value=id
  sessionStorage.setItem('scada-job',id)
  job.value=undefined;results.value=undefined;only.value='all';notice.value=''
}
function stop(){++tick;subscription?.abort()}
function show(detail:Detail){
  if(detail.task_id!==selected.value||detail.revision<(job.value?.revision??0))return
  if(detail.recovered)
    notice.value='后端已重启，已恢复任务并保留已完成的文件。'
  if(job.value&&job.value.run_id!==detail.run_id)results.value=undefined
  job.value=detail
  list.value=list.value.map(j=>j.task_id===detail.task_id?detail:j)
}
async function refresh(){
  stop()
  const round=tick
  const {signal}=subscription=new AbortController()
  link.value='syncing'
  const read=<T,>(path:string)=>call<T>(path,undefined,signal)
  const readList=async()=>{
    const data=await read<{items:Job[];active:boolean;capacity:{workers:number}}>('')
    if(signal.aborted)return
    slots.value=data.capacity.workers;health.value=data.active
    list.value=data.items
  }
  try{
    await readList()
    if(signal.aborted)return
    if(!list.value.some(x=>x.task_id===selected.value))select(list.value[0]?.task_id||'')
    if(!selected.value)return
    const id=selected.value
    const snapshot=async()=>{
      const detail=await read<Detail>('/'+id)
      if(signal.aborted)return true
      show(detail)
      if(detail.counts.completed&&(!running(detail)||pollingOnly)){
        const res=await read<Results>('/'+id+'/results')
        if(!signal.aborted&&res.revision===detail.revision)results.value=res
      }
      return !running(detail)
    }
    const done=await snapshot()
    if(signal.aborted)return
    loading.value=false
    remember()
    if(!done){
      await monitor(id,{
        signal,state:name=>{if(round===tick)link.value=name},
        receive:e=>{
          if(round!==tick||!job.value)return
          if(e.event_type==='task_recovered')notice.value='后端已重启，已恢复任务并保留已完成的文件。'
          if(e.event_type==='snapshot')notice.value='已从服务器快照同步任务。'
          show(applyEvent(job.value,e))
        },
        poll:async()=>{
          if(pollingOnly)await readList()
          return snapshot()
        },
        terminal:()=>!!job.value&&!running(job.value)
      })
      if(signal.aborted||(link.value as Link)==='denied')return
      if(!pollingOnly&&!(await snapshot())){void refresh();return}
    }
    if(!signal.aborted){link.value='closed';remember()}
  }catch(e){if(round===tick&&!signal.aborted)error.value=friendly(e)}
  finally{if(round===tick)loading.value=false}
}
function suspend(){remember();stop()}
function resume(e:PageTransitionEvent){if(e.persisted)void refresh()}
// 用户要提前查看已完成的分析时才加载明细，正常推送期间不额外轮询。
async function preview(){
  const current=job.value,round=tick
  if(!current||!subscription)return
  try{
    const res=await call<Results>('/'+current.task_id+'/results',undefined,subscription.signal)
    if(round!==tick||job.value?.run_id!==current.run_id||!running(job.value))return
    const ready=new Set(job.value.files.filter(f=>f.status==='completed').map(f=>f.dataset_id))
    results.value={...res,items:res.items.filter(v=>ready.has(v.scope.dataset_id))}
  }catch(e){if(round===tick)error.value=friendly(e)}
}
function pick(id:string){select(id);error.value='';void refresh()}
async function mutate(action='submit'){
  if(busy.value)return
  stop();error.value='';busy.value=true
  try{
    if(action==='submit'){
      const scope=mode.value==='farms'?{farms:[...chosen.value].sort()}:mode.value==='files'?
        {dataset_ids:[...files.value].sort()}:{dataset_ids:[props.current?.dataset_id],start:props.start,end:props.end}
      const payload=JSON.stringify(scope)
      // 响应丢失后同一次提交沿用幂等键。收到服务端任务号才开始下一次提交。
      if(payload!==lastPayload||!requestKey)requestKey=crypto.randomUUID()
      lastPayload=payload
      const r=await call<{task_id:string}>('',{...scope,idempotency_key:requestKey})
      requestKey=''; select(r.task_id)
    }else if(job.value){
      const j=job.value
      await call('/'+j.task_id+'/'+action,action==='cancel'?{}:{revision:j.revision})
      select(j.task_id)
    }
  }catch(e){if(!controller.signal.aborted)error.value=friendly(e)}
  finally{busy.value=false;if(!controller.signal.aborted)await refresh()}
}
function inspectable(value:Value){
  const r=value.scope.rules
  return !value.scope.reference_start&&r.min_samples===30&&r.bin_width===.5&&r.consecutive===6&&r.min_reference===.01&&r.min_total===.01
}
onMounted(()=>{
  window.addEventListener('pagehide',suspend)
  window.addEventListener('pageshow',resume)
  void refresh()
})
onUnmounted(()=>{
  window.removeEventListener('pagehide',suspend)
  window.removeEventListener('pageshow',resume)
  suspend()
  controller.abort()
})
</script>
<template>
  <main class="shell jobs">
    <div class="jobhead">
      <div><h2>任务中心</h2><p>按文件独立分析同风速出力，离开页面后任务继续执行。</p></div>
      <div class="identity"><Users/>本地演示身份 {{userRef.slice(0,6)}} <i/> 会话 {{session_id.slice(2,8)}}
        <a href="/" target="_blank" rel="noopener">新会话 <ArrowUpRight/></a></div>
    </div>
    <section class="sheet compose">
      <div class="jline">
        <h2><FileStack/>新建分析</h2>
        <div class="mode"><button v-for="(label,k) in {farms:'按风场',files:'按文件',current:'当前选区'}" :key="k"
          :class="{active:mode===k}" @click="mode=k">{{label}}</button></div>
        <span class="pool"><Activity/>{{health?'本机并发 '+slots+' 个文件':'调度器未运行'}}</span>
      </div>
      <div class="selection">
        <div class="farms" v-if="mode==='farms'">
          <label v-for="f in farms" :key="f.farm_id" :class="{checked:chosen.includes(f.farm_id)}">
            <input type="checkbox" :value="f.farm_id" v-model="chosen"/><b>{{f.farm_id}} 场</b>
            <span>{{f.scanned}} 份</span><small v-if="!f.status_verified">仅原码统计</small>
          </label>
        </div>
        <details v-else-if="mode==='files'" class="selector">
          <summary>选择文件 · 已选 {{files.length}} 份</summary>
          <div><label v-for="d in listing.datasets" :key="d.dataset_id">
            <input type="checkbox" v-model="files" :value="d.dataset_id"/>{{d.dataset_id}}　{{d.asset_id}} 号机组</label></div>
        </details>
        <span v-else>{{current?.dataset_id||'未选文件'}}　{{start.replace('T',' ')}} 至 {{end.replace('T',' ')}}</span>
        <button class="primary submitjob" :disabled="busy||!size||!health" @click="mutate()"><Play/>提交分析 · {{size}} 份</button>
      </div>
      <small>{{mode==='current'?'使用出力分析页的时间选区。':'各文件使用自己的默认评估段，不拼接匿名时间轴。'}} 参照曲线沿用出力分析默认参数。</small>
    </section>
    <p v-if="error" class="joberror" role="alert">{{error}} <button @click="error='';refresh()">重新加载</button></p>
    <div class="jobgrid">
      <aside class="jobrail">
      <section class="sheet joblist">
        <div class="jline"><h2><History/>本会话任务</h2><button title="刷新任务" aria-label="刷新任务" :disabled="busy" @click="error='';refresh()"><RotateCw/></button></div>
        <p v-if="!list.length">{{loading?'正在读取任务…':'还没有任务，请先选择分析范围。'}}</p>
        <button v-if="!list.length&&!loading&&previous" class="restorejob" @click="reopen">恢复上次任务</button>
        <button v-for="j in list" :key="j.task_id" :disabled="busy" class="jobrow" :class="{selected:j.task_id===selected}" @click="pick(j.task_id)">
          <span><b>{{j.total}} 份文件 · {{j.task_id.slice(0,8)}}</b><em :class="j.status">{{labels[j.status]}}</em></span>
          <progress :value="j.progress" max="1"></progress>
          <span><small>{{stamp(j.created)}}</small><small>{{j.counts.completed}} / {{j.total}}</small></span>
        </button>
      </section>
      <section v-if="job" class="sheet joblog">
        <h2><Activity/>执行日志 <small>最近 {{log?.length}} 条</small></h2>
        <ol><li v-for="line in log" :key="line.seq">
          <time>{{stamp(line.at).split(' ').pop()}}</time>
          <span>{{line.dataset_id}} {{line.message||line.action}}</span>
        </li></ol>
      </section>
      </aside>
      <section class="sheet jobdetail" v-if="job" :data-revision="job.revision" :data-completed="job.counts.completed"
        :data-task="job.task_id" :data-run="job.run_id" :data-results="results?.items.length">
        <div class="jline">
          <h2><Layers3/>任务 {{job.task_id.slice(0,8)}} <em data-testid="job-state" :class="job.status">{{labels[job.status]}}</em></h2>
          <button class="jobaction" :disabled="busy" v-if="running(job)" @click="mutate('cancel')"><Square/>取消任务</button>
          <button class="jobaction" :disabled="busy" v-else-if="job.status==='cancelled'||stale.size" @click="mutate('resume')"><Play/>继续任务</button>
          <button class="jobaction" :disabled="busy" v-else-if="job.counts.failed" @click="mutate('retry')"><RotateCw/>重试失败项</button>
        </div>
        <div class="linkrow">
          <span class="streamstate" :data-state="link" role="status">{{names[link]}}</span>
          <span v-if="calculating">正在计算 <b>{{calculating}}</b></span>
          <span v-else>运行批次 {{job.run_id.slice(0,8)}}</span>
        </div>
        <p v-if="notice" class="streamnotice">{{notice}}</p>
        <div class="summaryjob">
          <div><span>处理进度</span><b>{{percentDone(job)}}</b></div>
          <div><span>已完成 / 文件数</span><b>{{job.counts.completed}} <i>/ {{job.total}}</i></b></div>
          <div><span>失败</span><b :class="{warn:job.counts.failed}">{{job.counts.failed}}</b></div>
          <div><span>缓存命中</span><b>{{job.cache_hits}}</b></div>
          <div><span>累计耗时</span><b>{{duration(job.elapsed_ms)}}</b></div>
        </div>
        <progress :value="job.progress" max="1"></progress>
        <div class="clock"><Clock3/>开始于 {{stamp(job.started)}} <span v-if="running(job)">执行中 {{job.counts.running}}　排队 {{job.counts.queued}}</span>
          <span v-else-if="job.counts.cancelled">已取消 {{job.counts.cancelled}} 份，已完成结果保留</span>
          <span v-else-if="results">可计算差距 {{results.comparable_files}} 份</span></div>
        <p v-if="stale.size" class="joberror">有 {{stale.size}} 份来源或算法已变更，已隐藏过期数值。请继续任务重新计算。</p>
        <div class="jline resulthead"><h2><ListChecks/>文件明细</h2>
          <button v-if="running(job)&&job.counts.completed" class="jobaction" @click="preview">查看已完成结果</button>
          <select v-model="only" aria-label="筛选文件状态"><option value="all">全部状态</option>
            <option v-for="(label,k) in labels" :key="k" :value="k">{{label}}</option></select>
        </div>
        <div class="jobtable">
          <table><thead><tr><th>文件 / 机组</th><th>执行状态</th><th>排队 / 计算</th><th>可比样本</th><th>覆盖率</th><th>出力差距</th><th>偏低段</th><th>复核</th></tr></thead>
            <tbody><tr v-for="f in filtered" :key="f.dataset_id">
              <td><b>{{f.dataset_id}}</b> · {{assets.get(f.dataset_id)}} 号</td>
              <td><em :class="f.status">{{stale.has(f.dataset_id)?'待重算':f.error?explain[f.error]||'失败':f.cache_hit?'复用结果':labels[f.status]}}</em></td>
              <td data-label="排队 / 计算">{{duration(f.queue_ms)}} / {{duration(f.compute_ms)}}</td>
              <template v-for="v in [values.get(f.dataset_id)]">
                <template v-if="v">
                  <td data-label="可比样本">{{num(v.counts.comparable)}}</td><td data-label="覆盖率">{{percent(v.coverage)}}</td>
                  <td data-label="出力差距" :class="{warn:(v.relative_gap??0)>0}">{{v.relative_gap===null?v.reason_codes.includes('STATUS_UNVERIFIED')?'状态未核实':'依据不足':v.relative_gap.toFixed(2)+'%'}}</td>
                  <td data-label="偏低段">{{v.relative_gap===null?'—':v.windows}}</td>
                  <td data-label="复核"><button v-if="inspectable(v)" @click="emit('inspect',f.dataset_id,v.scope.start,v.scope.end)" :aria-label="'复核 '+f.dataset_id"><ChevronRight/></button><span v-else>自选参数</span></td>
                </template><td v-else colspan="5">{{running(job)&&f.status==='completed'?'已保存，任务结束后自动加载':'—'}}</td>
              </template>
            </tr></tbody>
          </table>
          <p v-if="!filtered.length">当前筛选没有匹配文件。</p>
        </div>
        <small class="jobnote">正差距表示低于参照。文件间仅列示独立结果，不合计发电量。</small>
      </section>
      <section v-else class="sheet jobempty"><Database/><h2>{{loading?'读取任务中…':'选择一项任务查看文件进度'}}</h2><p>每完成一份文件就保存一次结果。页面刷新后可继续查看。</p></section>
    </div>
  </main>
</template>
