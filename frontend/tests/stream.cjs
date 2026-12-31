// 独立临时库、真实生产构建和 Edge。暂停只推迟计算，不伪造任何进度、文件或业务值。
const {chromium}=require('playwright')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const [mode,url,out,tmp]=process.argv.slice(2)
assert.equal(new URL(url).hostname,'127.0.0.1')
const wait=ms=>new Promise(r=>setTimeout(r,ms))
const errors=[]
const write=(file,data)=>fs.writeFileSync(path.join(out,file),JSON.stringify(data,null,2),{flag:'wx'})
const mark=name=>fs.writeFileSync(path.join(tmp,name),'1')
const release=()=>fs.rmSync(path.join(tmp,'pause'),{force:true})
const state=(p,s)=>p.locator('.streamstate[data-state="'+s+'"]').waitFor()
const shot=(p,name)=>p.screenshot({path:path.join(out,name+'.png')})
const node=p=>p.locator('.jobdetail')
const info=p=>node(p).evaluate(el=>({...el.dataset}))
const done=(p,n=73)=>p.locator('.jobdetail[data-results="'+n+'"] [data-testid=job-state].completed').waitFor()
const advance=(p,n)=>p.waitForFunction(target=>Number(document.querySelector('.jobdetail')?.dataset.completed)>=target,n)
const button=(p,name)=>p.getByRole('button',{name,exact:true})
const probe=async ctx=>(await ctx.request.get(url+'__probe')).json()
async function resources(ctx,n){
  for(let i=0;i<100;i++){
    const r=await probe(ctx)
    // 任务调度线程在整个服务期保留一条无事务 WAL 连接。
    if(r.subscribers===n&&r.checked_out===1)return r
    await wait(80)
  }
  throw Error('订阅或连接未释放 '+JSON.stringify(await probe(ctx)))
}
async function open(browser,mobile=false){
  const ctx=await browser.newContext({locale:'zh-CN',viewport:mobile?{width:390,height:844}:{width:1440,height:1000}})
  ctx.setDefaultTimeout(45000)
  ctx.on('page',page=>page.on('pageerror',e=>errors.push(e.message)))
  return ctx
}
async function center(ctx,suffix=''){
  const p=await ctx.newPage()
  await p.goto(url+suffix)
  await button(p,'任务中心').click()
  await p.locator('.submitjob').waitFor()
  await p.waitForFunction(()=>!document.querySelector('.joblist')?.textContent.includes('正在读取'))
  return p
}
async function submit(p){
  const post=p.waitForResponse(r=>r.url()===url+'api/jobs'&&r.request().method()==='POST')
  await p.locator('.submitjob').click()
  const r=await post
  assert.equal(r.status(),202)
  const task=(await r.json()).task_id
  await p.locator('.jobdetail[data-task="'+task+'"]').waitFor()
  return task
}
async function cursor(p,val){
  return p.evaluate(value=>{
    const key='scada-cursor:'+sessionStorage.getItem('scada-thread')+':'+document.querySelector('.jobdetail').dataset.task
    if(value!==undefined)sessionStorage.setItem(key,String(value))
    return Number(sessionStorage.getItem(key))
  },val)
}
async function functional(browser){
  const ctx=await open(browser)
  let p=await center(ctx)
  const a=await submit(p)
  await state(p,'live')
  await advance(p,4)
  mark('pause')
  await wait(900)
  const origin=await info(p)
  assert.ok(+origin.completed>0&&+origin.completed<73)
  await shot(p,'01-live')
  await button(p,'查看已完成结果').click()
  await p.locator('.jobdetail[data-results="'+origin.completed+'"]').waitFor()
  const old=await cursor(p)
  await p.reload()
  await state(p,'live')
  assert.equal((await info(p)).task,a)
  assert.equal(+origin.completed,+(await info(p)).completed)
  // 将已收到的连续事件再传一次。刷新后的快照不得被旧记录覆盖。
  await cursor(p,1)
  await p.reload()
  await state(p,'live')
  await wait(400)
  assert.equal(await cursor(p),old)
  assert.deepEqual(await info(p),origin)
  await cursor(p,99999999)
  await p.reload()
  await p.locator('.streamnotice').filter({hasText:'快照'}).waitFor()
  assert.equal(await cursor(p),old)
  assert.deepEqual(await info(p),origin)
  const offlineAt=Date.now()
  await ctx.setOffline(true)
  await state(p,'offline')
  release()
  await shot(p,'02-offline')
  await wait(700)
  mark('pause')
  await wait(500)
  const onlineAt=Date.now()
  await ctx.setOffline(false)
  await state(p,'live')
  await advance(p,+origin.completed+1)
  const reconnected=Date.now()
  await shot(p,'03-reconnected')
  const caught=await info(p)
  await p.close()
  await resources(ctx,0)
  p=await center(ctx)
  await button(p,'恢复上次任务').click()
  await state(p,'live')
  assert.equal((await info(p)).task,a)
  const other=await open(browser,true)
  const bpage=await center(other)
  const b=await submit(bpage)
  await state(bpage,'live')
  const dual=await resources(ctx,2)
  assert.notEqual(a,b)
  const thread=await p.evaluate(()=>sessionStorage.getItem('scada-thread'))
  const foreign=await bpage.evaluate(()=>sessionStorage.getItem('scada-thread'))
  const sibling=(await (await ctx.request.post(url+'api/threads')).json()).thread_id
  const denied=[]
  for(const [client,id] of [[ctx,sibling],[other,thread],[other,foreign]]){
    const r=await client.request.get(url+'api/jobs/'+a+'/events',{headers:{'X-Thread-ID':id},timeout:4000})
    denied.push(r.status())
  }
  assert.deepEqual(denied,[404,404,404])
  await button(bpage,'取消任务').click()
  await button(bpage,'继续任务').waitFor()
  const cancelled=await info(bpage)
  await button(bpage,'继续任务').click()
  await state(bpage,'live')
  const resumed=await info(bpage)
  assert.equal(resumed.task,b)
  assert.notEqual(resumed.run,cancelled.run)
  await button(bpage,'取消任务').click()
  await button(bpage,'继续任务').waitFor()
  await other.close()
  await resources(ctx,1)
  console.log('refresh, stale/duplicate, offline, reopen, two identities, cancel/resume OK')
  let blocked=true
  await p.route('**/events',route=>blocked?route.fulfill({status:503,body:''}):route.continue())
  await p.reload()
  await state(p,'fallback')
  const s=(await probe(ctx)).requests
  await wait(2100)
  const polled=(await probe(ctx)).requests-s
  assert.ok(polled>=1)
  await shot(p,'04-fallback')
  blocked=false
  await state(p,'live')
  const restored=await resources(ctx,1)
  await wait(2000)
  const idleRequests=(await probe(ctx)).requests-restored.requests
  assert.equal(idleRequests,0)
  await p.unroute('**/events')
  await button(p,'出力分析').click()
  await resources(ctx,0)
  await button(p,'任务中心').click()
  await state(p,'live')
  const before=await info(p)
  mark('crash')
  await state(p,'fallback')
  await shot(p,'05-restarting')
  await state(p,'live')
  await p.locator('.streamnotice').filter({hasText:'后端已重启'}).waitFor()
  const after=await info(p)
  assert.equal(before.task,after.task)
  assert.notEqual(before.run,after.run)
  assert.equal(before.completed,after.completed)
  await shot(p,'06-recovered')
  release()
  await done(p)
  await state(p,'closed')
  const final=await info(p)
  const closed=await resources(ctx,0)
  await shot(p,'07-complete')
  assert.equal(final.completed,'73')
  // 独立会话：让文件已被工作进程领取，在计算未返回时切换两项任务并取消第一项。
  mark('pause')
  const late=await open(browser)
  const q=await center(late)
  const one=await submit(q)
  await state(q,'live')
  await q.locator('.linkrow b').waitFor()
  const two=await submit(q)
  await state(q,'live')
  const pick=async task=>{
    await q.locator('.jobrow').filter({hasText:task.slice(0,8)}).click()
    await q.locator('.jobdetail[data-task="'+task+'"]').waitFor()
  }
  await pick(one)
  await state(q,'live')
  await resources(late,1)
  await button(q,'取消任务').click()
  await button(q,'继续任务').waitFor()
  const frozen=await info(q)
  release()
  for(let i=0;i<80&&!(await probe(late)).rejected_late;i++)await wait(100)
  const rejectedLate=(await probe(late)).rejected_late
  assert.ok(rejectedLate>0)
  await q.reload()
  await button(q,'继续任务').waitFor()
  assert.deepEqual(await info(q),frozen)
  await pick(two)
  await advance(q,1)
  await button(q,'取消任务').click()
  await button(q,'继续任务').waitFor()
  await late.close()
  await resources(ctx,0)
  assert.deepEqual(errors,[])
  write('browser.json',{origin,caught,old,offline_ms:onlineAt-offlineAt,reconnect_ms:reconnected-onlineAt,
    dual,denied,cancelled,resumed,polled,idleRequests,before,after,final,closed,frozen,rejectedLate,errors})
  await ctx.close()
  console.log('poll fallback, resume SSE, process recovery, terminal release OK')
}

// 仅读取本次页面实际消费的流字节，既不复制请求也不影响 Last-Event-ID。记录 UI 的真实 DOM 更新时间。
function observe(){
  const stamp=()=>performance.timeOrigin+performance.now()
  const sample=window.sample={frames:[],changes:[],opened:[]}
  const send=window.fetch
  window.fetch=async function(input,init){
    const route=String(input)
    if(route==='/api/jobs'&&init?.method==='POST')sample.start=stamp()
    const r=await send.apply(this,arguments)
    if(!route.endsWith('/events')||!r.ok||!r.body)return r
    sample.opened.push(stamp())
    const get=r.body.getReader.bind(r.body)
    r.body.getReader=()=>{
      const reader=get()
      const read=reader.read.bind(reader)
      let pending=''
      const decoder=new TextDecoder()
      reader.read=async()=>{
        const chunk=await read()
        if(!chunk.done){
          pending+=decoder.decode(chunk.value,{stream:true})
          const parts=pending.split('\n\n')
          pending=parts.pop()
          for(const item of parts){
            const match=item.match(/^id: (\d+)/m)
            if(match)sample.frames.push(+match[1])
          }
        }
        return chunk
      }
      return reader
    }
    return r
  }
  new MutationObserver(()=>{
    const el=document.querySelector('.jobdetail')
    if(!el||!sample.start)return
    const seq=Number(el.dataset.revision)
    if(seq!==sample.changes.at(-1)?.seq)sample.changes.push({seq,at:stamp(),n:Number(el.dataset.completed)})
  }).observe(document.body,{subtree:true,attributes:true,childList:true,attributeFilter:['data-revision']})
}
async function trial(browser,type,index,interrupt){
  const ctx=await open(browser)
  const p=await center(ctx,type==='poll'?'?progress=poll':'')
  await p.evaluate(observe)
  const base=await resources(ctx,0)
  const task=await submit(p)
  let online=null
  if(interrupt){
    await advance(p,5)
    await ctx.setOffline(true)
    await wait(1250)
    online=await p.evaluate(()=>performance.timeOrigin+performance.now())
    await ctx.setOffline(false)
  }
  await done(p)
  await state(p,'closed')
  const sample=await p.evaluate(()=>({...window.sample,end:performance.timeOrigin+performance.now()}))
  const end=await resources(ctx,0)
  const result={type,index,task,workers:base.workers,online,...sample}
  for(const k of ['requests','connections','pushes','upload','download'])result[k]=end[k]-base[k]
  assert.equal(result.connections,type==='poll'?0:interrupt?2:1)
  assert.deepEqual(errors,[])
  write(type+'-'+index+'.json',result)
  await ctx.close()
  console.log(type,index,task,result.requests,result.connections,result.frames.length)
}
async function main(){
  const browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking','--no-first-run']})
  try{
    if(mode==='functional')await functional(browser)
    else {
      // 用独立身份预热进程池，不复用测量任务的业务缓存。
      const warm=await open(browser)
      const page=await center(warm)
      await submit(page)
      await done(page)
      await warm.close()
      for(let n=1;n<=6;n++){
        for(const method of n%2?['poll','sse']:['sse','poll'])await trial(browser,method,n,n>3)
      }
    }
  }catch(e){
    for(const ctx of browser.contexts())for(const p of ctx.pages()){
      await shot(p,'error-'+Date.now()).catch(()=>{})
      console.log('last state',await p.locator('.jobdetail').getAttribute('data-revision',{timeout:500}).catch(()=>null))
    }
    throw e
  }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
