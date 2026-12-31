import {session_id,bindForecastSession,type Action,type Budget} from './data'

export type Mode='blind'|'evaluation'
export interface Dataset {dataset_id:string;farm_id:string;asset_id:string;start:string;last:string;evaluation_start:string;reason:string|null}
export interface HistoryWindow {t:string;start:string;observed:number;values:(number|null)[]}
export interface Choice {task_id:string;forecast_id:string|null;scope:{power:string;dataset_id:string;asset_id:string;farm_id:string};history:HistoryWindow;revision:number}
export interface Trace {actions:Action[];remaining:Budget}
export interface Point {target:string;baseline:number;ridge:number|null;horizon:number;reason:string|null}
export interface Frozen {forecast_id:string;model_version:string|null;points:Point[];explanation:string;train_cutoff:string|null;trace:Trace;input_version:string}
export interface Reveal {forecast_id:string;scores:{target:string;actual:number|null;baseline_ae:number|null;ridge_ae:number|null;reason:string|null}[];trace:Trace}
export interface Metric {farm_id:string;asset_id:string;dataset_id:string;horizon:number;common:number;candidates:number;baseline:number;truth:number;ridge:number;baseline_scored:number;baseline_mae:number|null;ridge_mae:number|null;baseline_rmse:number|null;ridge_rmse:number|null;improvement:number|null;coverage:number|null;verdict:string;macro:number|null;included:number;assets:number}
export interface Report {overall:Metric[];farms:Metric[];assets:Metric[];files:Metric[];trace:Trace}
export const fmt=(v?:number|null)=>v==null?'—':v.toFixed(6)
export const pct=(v?:number|null)=>v==null?'—':(v*100).toFixed(2)+'%'
export const entry='/api/forecast'
export async function call<T>(route:string,signal:AbortSignal,body?:object,init=false):Promise<T>{
  const r=await fetch(route,{method:body?'POST':'GET',signal,cache:'no-store',credentials:'same-origin',
    headers:init?{'Content-Type':'application/json'}:{'Content-Type':'application/json','X-Thread-ID':session_id},
    body:body?JSON.stringify(body):undefined})
  if(!r.ok){
    const detail=(await r.json().catch(()=>({}))).detail
    throw Error(typeof detail==='string'?detail:'本机请求失败，请重试。')
  }
  return r.json()
}
export async function connect(mode:Mode,signal:AbortSignal){
  const k='forecast-thread-'+mode
  const thread_id=sessionStorage.getItem(k)
  const open=(id:string|null)=>call<{thread_id:string;revision:number;selected:boolean}>(entry+'/session',signal,{thread_id:id,mode},true)
  let result
  try{ result=await open(thread_id) }
  catch(e){if(signal.aborted||!thread_id)throw e;result=await open(null)}
  bindForecastSession(result.thread_id)
  sessionStorage.setItem(k,result.thread_id)
  return result
}
