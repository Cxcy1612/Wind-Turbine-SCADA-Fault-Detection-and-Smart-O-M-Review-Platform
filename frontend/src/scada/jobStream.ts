import {session_id} from './data'

// EventSource 不能设置 X-Thread-ID。fetch 同源流保留 HttpOnly Cookie 和原线程校验，
// 且允许用最后已应用的事件编号补发。只记录游标，不把凭据或业务结果写入浏览器日志。
export type Link = 'connecting'|'live'|'offline'|'fallback'|'syncing'|'poll'|'closed'|'denied'
export interface Item {
  dataset_id:string;status:Status;queue_ms:number|null;compute_ms:number|null;attempt:number;error:string|null;cache_hit:number
}
export const labels={queued:'排队中',running:'执行中',completed:'已完成',partial:'部分失败',failed:'执行失败',cancelled:'已取消'}
export type Status=keyof typeof labels
export interface Job {
  task_id:string; run_id:string;revision:number;status:Status;created:number;started:number|null;elapsed_ms:number
  total:number;cache_hits:number;progress:number;counts:Record<Exclude<Status,'partial'>,number>
}
export interface LogRow {seq:number;action:string;dataset_id:string|null;at:number;message:string}
export interface Detail extends Job {recovered:boolean;files:Item[];params:{farms:string[]};events:LogRow[]}
export interface Update {
  task_id:string;run_id:string;event_id:number;event_type:string;timestamp:number;file_id:string|null;status:Status
  started:number|null;elapsed_ms:number;total:number;cached:number;progress:number;message:string
  completed:number;failed:number;running:number;queued:number;cancelled:number
  file?:Item;files?:Item[];snapshot?:Detail
}

export function applyEvent(old:Detail,e:Update):Detail {
  if(e.task_id!==old.task_id||e.event_id<=old.revision)return old
  if(e.snapshot)return e.snapshot
  // 全量计数覆盖旧值，文件明细只应用已提交的差异。取消/恢复同时更新多份文件。
  const {completed,failed,running,queued,cancelled}=e
  const files=e.files??(e.file?old.files.map(f=>f.dataset_id===e.file_id?e.file!:f):old.files)
  const line:LogRow={seq:e.event_id,at:e.timestamp,action:e.event_type,dataset_id:e.file_id,message:e.message}
  return {...old,recovered:e.event_type==='task_recovered'||(old.recovered&&old.run_id===e.run_id),revision:e.event_id,run_id:e.run_id,status:e.status,started:e.started,elapsed_ms:e.elapsed_ms,
    cache_hits:e.cached,counts:{completed,failed,running,queued,cancelled},progress:e.progress,files,
    events:[line,...old.events].slice(0,32)}
}

export function wait(ms:number,signal:AbortSignal){
  return new Promise<void>(resolve=>{
    if(signal.aborted)return resolve()
    const timer=window.setTimeout(end,ms)
    function end(){
      clearTimeout(timer)
      window.removeEventListener('online',end)
      signal.removeEventListener('abort',end)
      resolve()
    }
    window.addEventListener('online',end)
    signal.addEventListener('abort',end)
  })
}
export class Denied extends Error {}

export async function consume<T extends Pick<Update,'task_id'|'event_id'|'run_id'|'event_type'>=Update>(
  id:string,after:number,signal:AbortSignal,open:()=>void,receive:(event:T)=>void,run?:string){
  const stream=new AbortController()
  const close=()=>stream.abort()
  let timeout=window.setTimeout(close,12000)
  signal.addEventListener('abort',close)
  window.addEventListener('offline',close)
  try{
    const response=await fetch((run?'/api/scada/runs/'+run:'/api/jobs/'+id)+'/events',{headers:{
      'Accept':'text/event-stream','X-Thread-ID':session_id,'Last-Event-ID':String(after)
    },cache:'no-store',credentials:'same-origin',signal:stream.signal})
    if([401,403,404].includes(response.status))throw new Denied()
    if(!response.ok||!response.body||!response.headers.get('content-type')?.startsWith('text/event-stream'))throw Error()
    open()
    const reader=response.body.getReader()
    const utf8=new TextDecoder()
    let pending=''
    while(!signal.aborted){
      clearTimeout(timeout)
      timeout=window.setTimeout(close,24000)
      const {done,value}=await reader.read()
      if(done)break
      // 一次读取可能包含多条事件，也可能只包含一个汉字的部分字节。
      pending=(pending+utf8.decode(value,{stream:true})).replace(/\r\n/g,'\n')
      let end:number
      while((end=pending.indexOf('\n\n'))>=0&&!signal.aborted){
        const lines=pending.slice(0,end).split('\n')
        pending=pending.slice(end+2)
        const data=lines.filter(s=>s.startsWith('data:')).map(s=>s.slice(5)).join('\n')
        if(!data)continue
        const e:T=JSON.parse(data)
        if(e.event_type==='heartbeat')continue
        if(e.task_id!==id||(run&&run!==e.run_id))throw Error()
        if(!Number.isSafeInteger(e.event_id)||e.event_id!==Number(lines.find(s=>s.startsWith('id:'))?.slice(3)))throw Error()
        if(e.event_type!=='snapshot'){
          if(e.event_id<=after)continue
          if(e.event_id!==after+1)throw Error()
        }
        receive(e)
        after=e.event_id
      }
    }
  }finally{
    clearTimeout(timeout);close()
    signal.removeEventListener('abort',close)
    window.removeEventListener('offline',close)
  }
}

export interface Transport {
  signal:AbortSignal
  state:(name:Link)=>void
  receive:(e:Update)=>void
  poll:()=>Promise<boolean>
  terminal:()=>boolean
}

export const pollingOnly=new URLSearchParams(location.search).get('progress')==='poll'
export const cursorKey=(id:string)=>'scada-cursor:'+session_id+':'+id

export async function monitor(id:string,io:Transport){
  const key=cursorKey(id)
  let after=Number(sessionStorage.getItem(key)??'0')
  let misses=0,finalReplay=false
  const {signal}=io
  while(!signal.aborted){
    if(!navigator.onLine){
      io.state('offline')
      await wait(1200,signal)
      continue
    }
    if(!pollingOnly){
      try{
        if(!misses)io.state('connecting')
        await consume(id,after,signal,()=>io.state('live'),e=>{
          if(signal.aborted)return
          io.receive(e)
          after=e.event_id
          sessionStorage.setItem(key,String(after))
          misses=0
        })
        if(signal.aborted||io.terminal())return
      }catch(ex){
        if(signal.aborted)return
        if(ex instanceof Denied){io.state('denied');return}
      }
      if(finalReplay&&io.terminal())return
      if(!navigator.onLine)continue
      misses++
    }
    // 只有流异常或显式选择旧版对照模式时，才按旧频率取快照。
    // 快照请求完成后才重试建流，两条通道从不并发地推进同一任务。
    io.state(pollingOnly?'poll':'fallback')
    const until=Date.now()+(pollingOnly?850:Math.min(8000,850*2**Math.min(misses-1,4)))
    do{
      await wait(850,signal)
      if(signal.aborted||!navigator.onLine)break
      try{
        if(await io.poll()){
          if(pollingOnly)return
          // 断线期间任务已结束，补取剩余事件一次。若流仍不可用则以终态快照结束。
          finalReplay=true
          break
        }
      }catch{ /* 后端重启过程中继续退避 */ }
    }while(!pollingOnly&&Date.now()<until)
  }
}
