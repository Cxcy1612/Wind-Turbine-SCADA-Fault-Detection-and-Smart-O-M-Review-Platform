import {session_id,type Action} from './data'
import {consume,wait,Denied} from './jobStream'

interface AgentUpdate {
  task_id:string;run_id:string;event_id:number;event_type:string;status:string
  action?:Action;reason?:string;events?:AgentUpdate[]
}
export async function command(route:string,task:string,signal?:AbortSignal){
  const r=await fetch('/api/scada/runs'+route,{method:'POST',signal,credentials:'same-origin',
    headers:{'Content-Type':'application/json','X-Thread-ID':session_id},
    body:route?undefined:JSON.stringify({session_id,task_id:task})})
  if(!r.ok)throw Error('运行记录不可用，请检查会话并重新分析。')
  return await r.json() as {run_id:string;status?:string}
}

export async function lastActions(run:string,task:string,signal:AbortSignal){
  const r=await fetch('/api/scada/runs/'+run,{signal,headers:{'X-Thread-ID':session_id},cache:'no-store'})
  if(!r.ok)return
  const data=await r.json() as {events:AgentUpdate[];terminal:boolean}
  if(!data.terminal)return
  const actions=new Map<string,Action>()
  for(const e of data.events){
    if(e.task_id!==task||e.run_id!==run)return
    if(e.action)actions.set(e.action.tool_call_id,e.action)
  }
  const end=data.events.at(-1)
  return {reason:end?.reason,rows:Array.from(actions.values()).map(a=>
    ['queued','running'].includes(a.status)?{...a,status:end?.status||'failed'}:a)}
}

// 重试的只有只读事件流。绝不在网络抖动后自动重提问答。
export async function watchTools(task:string,run:string,signal:AbortSignal,
  receive:(e:AgentUpdate)=>void,connection:(s:string)=>void){
  let cursor=0,done=false
  const apply=(e:AgentUpdate)=>{
    if(e.run_id!==run||e.task_id!==task||signal.aborted||e.event_id<=cursor)return
    receive(e)
    cursor=e.event_id
    done=e.event_type==='agent_end'
  }
  while(!signal.aborted&&!done){
    try{
      await consume<AgentUpdate>(task,cursor,signal,()=>connection('实时连接'),e=>{
        if(e.event_type==='snapshot'&&e.events){cursor=0;e.events.forEach(apply)}
        else apply(e)
      },run)
    }catch(e){
      if(e instanceof Denied){connection('会话不可用');return}
    }
    if(done||signal.aborted)return
    connection('断线重连中')
    await wait(800,signal)
  }
}
