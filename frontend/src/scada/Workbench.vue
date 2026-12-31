<script setup lang="ts">
import {computed,ref,watch,onMounted,nextTick,onUnmounted} from 'vue'
import {Wind,ChartNoAxesCombined,History as Clock,Database,ChevronDown,Download,RefreshCw,SlidersHorizontal,
 ArrowDownRight,Target,Layers3,ScanSearch,FileJson,CircleHelp,X,LoaderCircle,AlertCircle,MapPin,ArrowUpRight,Box,ChevronsRight,ListChecks} from 'lucide-vue-next'
import {request,friendly} from '../api'
import {api,num,post,session_id,initSession,when,short,percent,reason,color,type Listing,type Analysis,type History,type Period} from './data'
import Charts from './Charts.vue'
import JobCenter from './JobCenter.vue'
import {ChartSpline} from 'lucide-vue-next'
function m5(mode:string){location.assign('/?mode='+mode)}
function similar(){location.assign('/?mode=similarity')}
function replay(){location.assign('/?mode=blind')}
const jobs=ref(false)
watch(jobs,active=>sessionStorage.setItem('scada-view',active?'jobs':'analysis'))
import Assistant from './Assistant.vue'
import HistoryCards from './HistoryCards.vue'

const listing=ref<Listing>(), result=ref<Analysis|History>()
const m=computed(()=>result.value?.kind==='raw'?result.value:undefined)
const history=ref(false), farm=ref(''), asset=ref(''), file=ref(''), event=ref('')
const from=ref(''),to=ref(''), selected=ref<Period>()
const modal=ref<HTMLDialogElement>(),dialog=ref<'scope'|'audit'>('audit')
const tab=ref('持续偏低'),error=ref(''),busy=ref(false),down=ref(''),downloadError=ref('')
const files=computed(()=>listing.value?.datasets.filter(d=>d.farm_id===farm.value)||[])
const assets=computed(()=>[...new Set(files.value.map(d=>d.asset_id))].sort((a,b)=>Number(a)-Number(b)))
const options=computed(()=>files.value.filter(d=>!asset.value||d.asset_id===asset.value))
const current=computed(()=>files.value.find(d=>d.dataset_id===file.value))
const summary=computed(()=>listing.value?.summary)
const change=computed(()=>m.value && (m.value.scope.start.slice(0,16)!==from.value.slice(0,16)||m.value.scope.end.slice(0,16)!==to.value.slice(0,16)))
const gap=computed(()=>m.value?.values.relative_gap)
const states=computed(()=>m.value?.values.states.filter(s=>s.count)||[])
const tabs=['持续偏低','排除明细','风速分箱','数据质量']
let ctrl:AbortController
function begin(){
  ctrl?.abort()
  ctrl=new AbortController()
  error.value=downloadError.value=down.value=''
  busy.value=true;selected.value=undefined;result.value=undefined;tab.value=tabs[0]
  return ctrl.signal
}
const message=(e:unknown,s:AbortSignal)=>{if(!s.aborted)error.value=friendly(e)}
async function boot(){
  const signal=begin()
  try{
    await initSession(signal)
    const cat=await request<Listing>(api+'/datasets',signal)
    if(signal.aborted)return
    listing.value=cat
    const entry=new URLSearchParams(location.search).get('mode')
    jobs.value=entry==='jobs'||(!entry&&sessionStorage.getItem('scada-view')==='jobs')
    const d=cat.datasets.find(x=>x.dataset_id===file.value)||cat.datasets.find(x=>x.power_ready)||cat.datasets[0]
    if(d){farm.value=d.farm_id;file.value=d.dataset_id;asset.value=''}
    event.value=cat.archives.find(x=>x.event_id===d?.event_id)?.event_id || cat.archives[0]?.event_id || ''
    history.value=(entry==='history'||!d)&&!!event.value
    if(history.value)await analyze()
    else if(d)await restore()
  }catch(e){message(e,signal)}
  finally{if(!signal.aborted)busy.value=false}
}
function setMode(hist:boolean){
  jobs.value=false
  if(history.value===hist)return
  history.value=hist
  if(hist && current.value) {
    const key=current.value.event_id ?? current.value.dataset_id.split('-')[1]
    event.value=current.value.farm_id==='C' && listing.value?.archives.some(e=>e.event_id===key) ? key : ''
  }else if(!hist && event.value) {
    const choice=listing.value?.datasets.find(d=>d.farm_id==='C' && d.event_id===event.value && d.aligned)
    if(choice && choice.dataset_id!==file.value){
      farm.value=choice.farm_id; asset.value=''; file.value=choice.dataset_id;void restore()
      return
    }
  }
  void analyze()
}
async function restore(){
  if(!current.value)return
  from.value=current.value.default_start;to.value=current.value.default_end
  await analyze()
}
function filter(chooseFarm=false){
  if(chooseFarm)asset.value=''
  file.value=(options.value.find(d=>d.power_ready)||options.value[0])?.dataset_id||''
  void restore()
}
async function analyze(){
  const signal=begin()
  try{
    if(history.value){
      if(!event.value)return
      const r=await post<History>('/history',{farm_id:'C',event_id:event.value},signal)
      if(!signal.aborted && r.scope.event_id===event.value)result.value=r
    }else{
      const d=current.value
      if(!d)return
      const {farm_id,asset_id,dataset_id,event_id,data_version}=d
      const r=await post<Analysis>('/analysis',{farm_id,asset_id,dataset_id,event_id,data_version,start:from.value,end:to.value},signal)
      if(!signal.aborted && r.scope.dataset_id===file.value)result.value=r
    }
  }catch(e){message(e,signal)}
  finally{if(!signal.aborted)busy.value=false}
}
function range(start:string,end:string){from.value=start;to.value=end;void analyze()}
function open(kind:'scope'|'audit'){dialog.value=kind;modal.value?.showModal()}
async function focus(id:string){
  await nextTick()
  const node=document.getElementById(id)
  if(!node)return
  node.scrollIntoView({block:'nearest',behavior:'smooth'})
  node.animate([{boxShadow:'0 0 0 3px #22887c99'},{boxShadow:'none'}],{duration:1200})
}
function choose(w:Period){
  selected.value=w
  void focus('plots')
}
function locate(id:string){
  const x=result.value
  if(!x || !x.evidence_ids.includes(id))return
  const k=id.split('-')[0]
  if(k[0]==='L'&&m.value){
    const w=m.value.values.windows.find(p=>p.evidence_id===id)
    if(w)choose(w)
  }else if(k==='B'){tab.value=tabs[2];void focus('detail')}
  else void focus(k==='P'?'plots':k==='S'?'states':k)
}
async function save(fmt:'json'|'csv'){
  if(!result.value)return
  const task_id=result.value.task_id,signal=ctrl.signal
  down.value=fmt;downloadError.value=''
  try{
    const r=await fetch(api+'/export/'+fmt,{method:'POST',headers:{'Content-Type':'application/json'},
      signal,body:JSON.stringify({task_id,session_id})})
    if(!r.ok)throw new Error((await r.json()).detail)
    const blob=await r.blob()
    if(signal.aborted)return
    const link=document.createElement('a')
    link.href=URL.createObjectURL(blob);link.download='SCADA-'+task_id.slice(0,12)+'.'+fmt;link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),2000)
  }catch(e){if(!signal.aborted)downloadError.value=friendly(e)}
  finally{if(!signal.aborted)down.value=''}
}
function inspectFile(uid:string,start:string,end:string){
  const d=listing.value?.datasets.find(v=>v.dataset_id===uid)
  if(!d)return
  jobs.value=false;history.value=false;farm.value=d.farm_id;asset.value=d.asset_id;file.value=uid
  range(start,end)
}
onMounted(boot)
onUnmounted(()=>ctrl?.abort())
</script>
<template>
  <header class="top">
    <div class="shell">
      <h1><span><Wind/></span>风电 SCADA <i/> 运行复核台</h1>
      <nav>
        <button :class="{on:!history&&!jobs}" @click="setMode(false)"><ChartNoAxesCombined/>出力分析</button>
        <button :class="{on:history&&!jobs}" @click="setMode(true)"><Clock/>历史检测</button>
        <button @click="m5('review')"><ChartSpline/>智能复核 Agent</button>
        <button @click="replay"><ChartSpline/>历史盲回放</button>
        <button @click="similar"><ChartSpline/>相似历史检索</button>
        <button @click="m5('profiles')"><ChartNoAxesCombined/>机组对标</button>
        <button @click="m5('virtual')"><ChartSpline/>虚拟传感器</button>
        <button :class="{on:jobs}" :disabled="!listing" @click="jobs=true"><ListChecks/>任务中心</button>
      </nav>
      <button class="storage" @click="open('audit')" :disabled="!listing"><Database/>本地数据<i></i>{{summary?.readable??'…'}} 份</button>
    </div>
  </header>
  <JobCenter v-if="jobs && listing" :listing="listing" :current="current" :start="from" :end="to" @inspect="inspectFile"/>
  <main v-show="!jobs" class="shell">
    <form v-if="listing && (history||listing.datasets.length)" class="filters sheet" @submit.prevent="analyze">
      <div class="badge"><Clock/>历史复盘</div>
      <template v-if="!history">
        <label>风场<span><select aria-label="风场" v-model="farm" @change="filter(true)"><option v-for="f in listing.farms.filter(f=>listing?.datasets.some(d=>d.farm_id===f.farm_id))" :key="f.farm_id" :value="f.farm_id">{{f.farm_id}} 场</option></select><ChevronDown/></span></label>
        <label>机组<span><select aria-label="机组" v-model="asset" @change="filter()"><option value="">全部机组</option><option v-for="a in assets" :key="a" :value="a">{{a}} 号机组</option></select><ChevronDown/></span></label>
        <label>文件<span><select aria-label="数据文件" v-model="file" @change="restore"><option v-for="d in options" :key="d.dataset_id" :value="d.dataset_id">{{d.dataset_id.split('-')[1]}}.csv</option></select><ChevronDown/></span></label>
        <div class="dates">
          <input aria-label="区间起点" type="datetime-local" v-model="from" :min="current?.start" :max="current?.end" required/>至
          <input aria-label="区间终点" type="datetime-local" v-model="to" :min="current?.start" :max="current?.end" required/>
        </div>
        <button class="primary" type="submit" :disabled="busy"><RefreshCw/>{{change?'应用选区':'重新计算'}}</button>
      </template>
      <template v-else-if="listing.archives.length">
        <label>历史归档<span><select aria-label="历史事件" v-model="event" @change="analyze"><option v-if="!event" value="">选择归档事件</option><option v-for="e in listing.archives" :value="e.event_id">C 场 · 事件 {{e.event_id}}</option></select><ChevronDown/></span></label>
        <span class="sub">三路保留各自的检测窗口与证据来源</span>
      </template>
    </form>
    <div v-if="busy||error||!result" class="sheet empty" role="status">
      <template v-if="busy"><LoaderCircle class="spin"/>{{!listing?'正在清点本地文件，首次扫描可能需要数分钟…':'正在核对范围与证据…'}}</template>
      <template v-else>
        <AlertCircle/><h2>{{error|| (history?'缺少历史检测归档':'未找到可读的本地 SCADA 时序')}}</h2>
        <p v-if="!error">{{history?(listing?.archives.length?'当前文件没有对应的历史归档。请在上方单独选择 C 场事件。':'请核对本地离线、流式和 ConvAE 输出目录。'):(listing?.scan+' · 请核对 event_info.csv 与 feature_description.csv。')}}</p>
        <button class="secondary" @click="boot"><RefreshCw/>重新扫描</button>
      </template>
    </div>
    <template v-else>
      <div class="title">
        <div>
          <h2>{{history?'历史检测对照':'同风速出力分析'}}<span>{{result.scope.farm_id}} 场 <i/> {{result.scope.asset_id??'未核实'}} 号机组 <i/> {{result.scope.event_id===null?'事件未映射':'事件 '+result.scope.event_id}}</span></h2>
        </div>
        <div class="exports">
          <button v-if="m" @click="open('scope')"><CircleHelp/>计算口径</button>
          <button class="secondary" :disabled="!!down" @click="save('json')"><FileJson/>证据摘要</button>
          <button class="secondary" v-if="m" :disabled="!!down" @click="save('csv')"><Download/>导出明细</button>
        </div>
      </div>
      <div v-if="downloadError" class="warning">{{downloadError}}</div>
      <div v-if="change" class="warning">范围尚未应用，下方仍为 {{when(m?.scope.start||'')}} 至 {{when(m?.scope.end||'')}} 的结果。</div>
      <template v-if="m">
        <div v-if="m.reason_codes.length" class="warning">{{m.reason_codes.map(k=>reason(k,m!)).join(' · ')}}。只展示可核实的测量与状态统计。</div>
        <div v-if="m.quality.alignment_code==='TIME_UNVERIFIED'" class="warning">时间轴未核实，原始时序和归档分开展示。</div>
        <div class="metrics sheet">
          <div><span>相对出力差距<ArrowDownRight v-if="gap!=null && gap>0"/><ArrowUpRight v-else-if="gap!=null"/></span>
            <strong id="relative" :class="gap!=null && gap>0?'rust':'green'">{{gap==null?'不可用':(gap>0?'+':'')+gap.toFixed(2)+'%'}}</strong>
            <small>{{gap==null?'分母不足':gap>0?'低于参照':gap<0?'高于参照':'与参照相同'}}</small>
          </div>
          <div><span>可比覆盖率<Target/></span><strong id="coverage">{{percent(m.coverage)}}</strong><small>分母 {{num(m.counts.valid_state0)}} 格</small></div>
          <div><span>可比样本<Layers3/></span><strong id="comparable">{{num(m.counts.comparable)}}</strong><small>共 {{num(m.counts.expected)}} 格</small></div>
          <div><span>持续偏低片段<ScanSearch/></span><strong>{{m.counts.comparable?m.values.windows.length:'—'}}</strong><small>连续 ≥ {{m.parameters.consecutive}} 格</small></div>
        </div>
      </template>
      <div class="grid">
        <div class="left">
          <template v-if="m">
            <Charts :m="m" :selected="selected" @range="range" @select="choose" @reset="restore"/>
            <div class="sheet detail" id="detail">
              <div class="tabline">
                <button v-for="t in tabs" :key="t" @click="tab=t" :class="{active:tab===t}">{{t}}<b v-if="t===tabs[0] && m.counts.comparable">{{m.values.windows.length}}</b></button>
              </div>
              <template v-if="tab===tabs[0]">
                <div v-if="!m.values.windows.length" class="note">{{m.counts.comparable?'已检查 '+num(m.counts.comparable)+' 个可比点，未发现连续 '+m.parameters.consecutive+' 格严格低于 P10 的片段。':'可比点不足，无法判断持续偏低。'}}</div>
                <div v-else class="scroll">
                  <table class="periods"><thead><tr><th>证据</th><th>首末采样时刻</th><th>样本</th><th>跨度 / 覆盖</th><th></th></tr></thead>
                    <tbody><tr v-for="w in m.values.windows" :key="w.index" :class="{chosen:selected===w}" @click="choose(w)" :title="w.evidence_id">
                      <td>L{{w.index+1}}</td><td>{{short(w.start)}} – {{short(w.last)}}</td><td>{{w.samples}}</td><td>{{w.span_minutes}} / {{w.coverage_minutes??'—'}} 分钟</td>
                      <td><button :aria-label="'定位 L'+(w.index+1)"><MapPin/>定位</button></td>
                    </tr></tbody>
                  </table>
                </div>
                <div class="selection" v-if="selected">
                  <b>{{selected.evidence_id}}</b> · 实测连续低于同箱 P10，状态 0，共 {{selected.samples}} 格。
                  <button @click="range(selected.start,selected.end)">分析此段<ChevronsRight/></button><button @click="selected=undefined">取消定位</button>
                </div>
              </template>
              <div v-else-if="tab===tabs[1]" class="pairs">
                <p>按状态、测量、分箱和参照门槛依次排除。有效状态 0 共 {{m.counts.valid_state0}} 格，匹配参照 {{m.counts.matched}} 格。</p>
                <div v-for="(n,k) in m.counts.excluded"><span>{{reason(String(k),m)}}</span><b>{{n}} 格</b></div>
                <div>合计排除 <b>{{num(m.counts.expected-m.counts.comparable)}} 格</b></div>
              </div>
              <div v-else-if="tab===tabs[2]" class="scroll">
                <p class="note">{{m.reference.source}} · {{when(m.reference.start)}} 至 {{when(m.reference.end)}} · {{num(m.reference.samples)}} 点 · {{m.counts.valid_bins}} 个有效箱</p>
                <table><thead><tr><th>风速 {{m.unit.wind}}</th><th>样本</th><th>P10</th><th>P50</th><th>P90</th></tr></thead>
                  <tbody><tr v-for="b in m.reference.bins"><td>[{{b.left}}, {{b.right}})</td><td>{{b.samples}}</td>
                    <td v-for="val in [b.p10,b.p50,b.p90]">{{val?.toFixed(5)??'—'}}</td></tr></tbody></table>
              </div>
              <div v-else class="pairs scroll">
                <p>全文件 · {{m.quality.alignment}} · {{m.quality.rows}} 行 · 重复 {{m.quality.duplicates}} · 冲突 {{m.quality.conflicts.length}} · 缺行 {{m.quality.missing_rows}}</p>
                <p>{{m.quality.schema.wind}} / {{m.quality.schema.power}} · {{m.quality.data_version.slice(0,14)}}</p>
                <div v-for="g in m.quality.gaps">{{when(g.start)}} 至 {{when(g.end)}}<b>缺 {{g.missing}} 格</b></div>
                <p>末条观测后没有已核实的缺口终点。未插值，缺行不能证明停机。</p>
              </div>
            </div>
          </template>
          <HistoryCards v-else-if="result.kind==='history'" :m="result"/>
        </div>
        <aside>
          <section v-if="m" id="states" class="sheet ledger">
            <div class="head"><h2><Box/>运行状态</h2><small>共 {{num(m.counts.expected)}} 格</small></div>
            <div class="bar"><div v-for="s in states" :style="{width:percent(s.share),background:color(s.code)}"/></div>
            <div v-for="s in states" class="state"><i :style="{background:color(s.code)}"/>{{s.label}}<span>{{num(s.count)}} 格</span><b>{{percent(s.share)}}</b></div>
            <p v-if="m.counts.excluded.state_missing" class="caution">缺测不能证明停机。</p>
          </section>
          <Assistant :key="result.task_id" :m="result" :period="selected" :catalog="listing?.trace.actions||[]" @locate="locate"/>
        </aside>
      </div>
      <footer>本地只读 · 历史复盘　/　匿名时间仅在同一文件内比较　/　时间区间含起点、不含终点</footer>
    </template>
  </main>
  <dialog ref="modal" @click.self="modal?.close()">
    <div class="modal">
      <div class="head"><h2><SlidersHorizontal/>{{dialog==='audit'?'本地数据清单':'计算口径'}}</h2>
        <button aria-label="关闭" @click="modal?.close()"><X/></button></div>
      <template v-if="dialog==='audit' && summary && listing">
        <p>已扫描 {{summary.scanned}} 份文件，读到 {{num(summary.rows)}} 行，涉及 {{summary.assets}} 台机组。时间轴按文件隔离。</p>
        <div class="pairs"><div>可读时序<b>{{summary.readable}} 份</b></div><div>可对齐三路归档<b>{{summary.aligned}} 份</b></div>
          <div>可做同风速分析<b>{{summary.power}} 份</b></div><div>具备连续预测窗口（初筛）<b>{{summary.forecast_data}} 份</b></div></div>
        <p v-for="f in listing.farms"><b>{{f.farm_id}} 场 · {{f.scanned}} 份</b>　{{f.wind}} / {{f.power}}<br>{{f.missing.join(' · ') || (f.status_verified?'按本地状态说明统计':'状态定义待核实，仅列原码')}}</p>
        <p v-for="e in listing.errors">{{e.dataset_id}} · {{e.reason}}</p>
        <small>{{listing.scan}}</small>
      </template>
      <template v-else-if="m">
        <p>当前分析范围为 [{{when(m.scope.start)}}, {{when(m.scope.end)}})，步长 {{m.quality.step_seconds/60}} 分钟。原始测点为 {{m.quality.schema.wind}} 与 {{m.quality.schema.power}}。</p>
        <p>参照只取同文件选区前的状态 0 有效训练点，风速按 {{m.parameters.bin_width}} m/s 左闭右开分箱，每箱至少 {{m.parameters.min_samples}} 点。线性分位数法，P50 为参照，P10–P90 为历史分布范围，不跨空箱外推。</p>
        <p>差距 = 100 × Σ(参照 − 实测) / Σ参照。正数代表低于参照。逐点参照须大于 {{m.parameters.min_reference}}，合计分母须大于 {{m.parameters.min_total}}。覆盖率分母只含状态 0 且风速功率均有效的点。</p>
        <p>连续 {{m.parameters.consecutive}} 格严格低于 P10 才列入片段。首末跨度按时刻相减，覆盖按完整平均格计。原数据尺度不能直接换算发电量或收入。</p>
        <p>规则版本 {{m.parameters.algorithm}} · 统计线索不能直接确认故障。参考区间、排除计数与来源编号见证据摘要。</p>
      </template>
    </div>
  </dialog>
</template>
