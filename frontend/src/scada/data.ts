import { request } from '../api'

export const api='/api/scada'
export let session_id = ''
export let userRef = ''
export function bindForecastSession(id:string){session_id=id}

// 登录系统接入前，HttpOnly 凭据确定本地身份，当前标签页只保存线程号。
export async function initSession(signal: AbortSignal) {
  const existing = sessionStorage.getItem('scada-thread')
  const open = (id?:string|null) => fetch('/api/threads', {
    method:'POST', signal, headers:id ? {'X-Thread-ID':id} : {}
  })
  let r = await open(existing)
  if(existing && r.status===404) r=await open()
  if(!r.ok)throw new Error('本地会话初始化失败，请重试。')
  const info = await r.json()
  session_id=info.thread_id
  userRef=info.user_id
  sessionStorage.setItem('scada-thread',session_id)
}
export interface Budget {tools:number;steps:number;supplements:number;retries:number;seconds:number}
export interface Action {
  evidence_ids?:string[]
  tool_call_id:string;run_id:string;retries:number;remaining:Budget;new_evidence?:number;queue_ms:number
  error_type?:string;stop_reason?:string;limitation?:string;window?:{start:string;end:string;signal:string}
  tool:string; action:string; source:string; status:string; samples:number; latency_ms:number; cache_hit:boolean
}
export interface Dataset {
  dataset_id:string; farm_id:string; asset_id:string; event_id:string|null; start:string; end:string
  default_start:string; default_end:string; step_seconds:number; rows:number; data_version:string
  alignment:string; alignment_code:string|null; aligned:boolean; power_ready:boolean; status_verified:boolean; reason_codes:string[]
}
export interface Listing {
  summary:{scanned:number;readable:number;aligned:number;assets:number;rows:number;power:number;forecast_data:number}
  farms:{farm_id:string;scanned:number;missing:string[];status_verified:boolean;wind:string;power:string}[]
  datasets:Dataset[];archives:{event_id:string; channels:string[]}[];scan:string;trace:{actions:Action[]}
  errors:{dataset_id:string;reason:string}[]
}
export interface Point {
  index:number; time:string; wind:number|null; power:number|null; state:string; p10:number|null
  reference:number|null; below:boolean; reason:string|null
}
export interface Period {
  start:string;last:string;end:string;first:number;stop:number;index:number;samples:number
  span_minutes:number;coverage_minutes:number|null;evidence_id:string
}
export interface Bin {
  index:number;left:number;right:number;samples:number;p10:number|null;p50:number|null;p90:number|null
}
export interface State {code:string;label:string;count:number;share:number}
interface Common {
  task_id:string;scope:{farm_id:string;asset_id:string|null;dataset_id:string|null;event_id:string|null;start:string;end:string}
  trace:{actions:Action[]};evidence:Record<string,{evidence_id:string;rule:string}>
  evidence_ids:string[];reason_codes:string[]
}
export interface Analysis extends Common {
  kind:'raw';quality:Dataset & {missing_rows:number;duplicates:number;conflicts:string[];gaps:{start:string;end:string;missing:number}[]
    schema:{wind:string;power:string;wind_unit:string};splits:Record<string,{start:string;end:string}>}
  values:{states:State[];windows:Period[];relative_gap:number|null;reference_sum:number|null;deficit_sum:number|null}
  counts:{expected:number;valid_state0:number;matched:number;comparable:number;valid_bins:number;excluded:Record<string,number>}
  points:Point[];coverage:number|null;unit:{wind:string;power:string;relative_gap:string}
  reference:{source:string;start:string;end:string;bins:Record<string,Bin>;samples:number;valid_bins:number}
  parameters:{bin_width:number;consecutive:number;min_samples:number;min_reference:number;min_total:number;algorithm:string}
}
interface Card {source:string;start:string;end:string|null;samples:number;asset_id?:string}
export interface History extends Common {
  kind:'history';aligned:boolean;sampling:null|{missing:number;hours:number};cards:{
    get_offline_prediction:null|Card&{status:string;probability:number}
    get_streaming_episodes:null|Card&{count:number|null;buffer_hours:number|null;meaningful:boolean;episodes:{start:string;end:string}[]}
    get_early_warning:null|Card&{lead_days:number|null;lookback_start:string;detected:boolean;episodes:{start:string;end:string;windows:number;span_hours:number}[]}
  }
}
export interface Answer {
  task_id:string;citations:string[];answer:string;validated:boolean
  trace:{actions:Action[];run_id:string;remaining:Budget;total_ms:number;stop_reason?:string}
  partial?:{missing:string;obtained:string[];stop_reason:string;uncertain:string;advice:string}
  checks?:{start:string;end:string;count:number;side:string}[]
}
export const num=(n:number)=>n.toLocaleString('en-US')
export const when=(s:string|null)=>s?s.replace('T',' ').slice(0,16):'未核实'
export const short=(s:string)=>when(s).slice(5)
export const percent=(n:number|null)=>n==null?'不可用':(n*100).toFixed(2)+'%'
export const toTime=(s:string,mins:number)=>new Date(Date.parse(s+'Z')+60000*mins).toISOString().slice(0,19)
export const palette:Record<string,string>={'0':'#128579','1':'#c97b10','2':'#4b80bc','3':'#7961b4',
  '4':'#bc5158','5':'#8597ad','conflict':'#94334a','missing':'#d3dbe4',unknown:'#637382'}
export const color=(key:string)=>palette[key]||'#617d9d'
export const reason=(key:string,m:Analysis)=>({
  near_zero:'参照非正或接近零',insufficient_bin:'同箱样本不足',invalid_power:'功率缺失或无效',
  invalid_wind:'风速缺失或无效',MISSING_SIGNAL:'缺少必要信号',STATUS_UNVERIFIED:'状态定义未核实',
  SIGNAL_UNVERIFIED:'信号字典或单位未核实',NO_COMPARABLE_POINTS:'无可比样本',NO_TRAIN_SPLIT:'缺少训练划分',
  INSUFFICIENT_REFERENCE:'历史参照不足',SMALL_DENOMINATOR:'参照合计过小'
} as Record<string,string>)[key] || m.values.states.find(s=>'state_'+s.code===key)?.label || key
export const post=<T>(route:string,body:object,signal:AbortSignal)=>request<T>(api+route,signal,{session_id,...body})
