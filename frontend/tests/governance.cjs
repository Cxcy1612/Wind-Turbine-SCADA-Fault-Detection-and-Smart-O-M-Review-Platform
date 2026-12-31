// Playwright 只访问临时后端。暂停发生在真实计算进程内，测试不替换返回值。
const {chromium}=require('playwright')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const [url,dir,tmp]=process.argv.slice(2)
assert.equal(new URL(url).hostname,'127.0.0.1')
const proof={}
const gate=path.join(tmp,'hold'), reader=path.join(tmp,'reader')
const sleep=ms=>new Promise(r=>setTimeout(r,ms))
async function until(fn){
  const before=Date.now()
  while(!fn()){if(Date.now()-before>12000)throw Error('浏览器状态转换超时');await sleep(50)}
}
async function check(browser,name,width,height){
  const ctx=await browser.newContext({viewport:{width,height},locale:'zh-CN'})
  const page=await ctx.newPage(),issues=[],cursors=[]
  page.setDefaultTimeout(35000)
  page.on('pageerror',e=>issues.push(e.message))
  page.on('request',req=>{
    const u=new URL(req.url())
    if(u.origin!==new URL(url).origin)issues.push('外部请求')
    if(u.pathname.startsWith('/api/scada/runs/')&&u.pathname.endsWith('/events'))
      cursors.push(Number(req.headers()['last-event-id']))
  })
  const click=text=>page.getByRole('button',{name:text,exact:true}).click()
  const wait=key=>page.waitForResponse(r=>r.url().endsWith('/api/scada/'+key))
  const shot=async tag=>{
    await page.mouse.move(1,1)
    await page.screenshot({path:path.join(dir,name+'-'+tag+'.png'),fullPage:true})
  }
  try{
    await page.goto(url)
    await page.locator('.metrics').waitFor()
    await click('历史检测')
    await page.locator('.records').waitFor()
    const history=wait('history')
    await page.getByLabel('历史事件').selectOption('36')
    assert.equal((await (await history).json()).sampling.missing,144)
    const ask=()=>click('补检缺口前后的功率采样')
    if(name==='desktop'){
      fs.writeFileSync(gate,'wait')
      const reply=wait('chat')
      await ask()
      await until(()=>fs.existsSync(reader)&&fs.statSync(reader).size>0)
      const pid=Number(fs.readFileSync(reader,'utf8'))
      await page.getByText('执行中',{exact:true}).first().waitFor()
      await shot('live')
      const cancelled=page.waitForResponse(r=>r.url().endsWith('/cancel'))
      await click('取消执行')
      assert.equal((await cancelled).status(),200)
      assert.equal((await reply).status(),409)
      await page.locator('.assistant [role="alert"]').waitFor()
      await until(()=>{try{process.kill(pid,0);return false}catch(e){return e.code==='ESRCH'}})
      await page.locator('.assistant>.tool-detail summary').click()
      await page.locator('.assistant>.tool-detail strong').filter({hasText:'已取消'}).waitFor()
      await shot('cancelled')
      proof.cancel={pid_released:true,confirmed:true}
      fs.unlinkSync(reader)
    }
    fs.writeFileSync(gate,'wait')
    const reply=wait('chat')
    await ask()
    await until(()=>fs.existsSync(reader)&&fs.statSync(reader).size>0)
    await page.getByText('执行中',{exact:true}).first().waitFor()
    // 中止真实 SSE 的 fetch，不取消 POST。重连时后端从 SQLite 补发遗漏的工具事件。
    await page.evaluate(()=>window.dispatchEvent(new Event('offline')))
    await page.getByText('断线重连中',{exact:true}).waitFor()
    await shot('reconnect')
    await until(()=>cursors.some(v=>v>0))
    await page.getByText('实时连接',{exact:true}).first().waitFor()
    fs.unlinkSync(gate)
    const res=await reply,body=await res.json()
    assert.equal(res.status(),200)
    assert.equal(body.generation,'local_rules')
    assert.ok(body.validated&&body.checks.length===2)
    assert.match(body.answer,/144.*24.*不能证明停机/)
    const detail=page.locator('.messages .tool-detail').last()
    await detail.locator('summary').click()
    assert.equal(await detail.locator('li').count(),body.trace.actions.length)
    assert.equal(await detail.locator('li svg').count(),3)
    assert.match(await detail.innerText(),/剩余预算/)
    assert.equal(await detail.locator('code').allInnerTexts().then(a=>a.join(',')),'read_scada_evidence,inspect_window,inspect_window')
    await page.evaluate(()=>{const p=document.querySelector('.messages');p.scrollTop=p.scrollHeight})
    await shot('details')
    await detail.screenshot({path:path.join(dir,name+'-tools.png')})
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
    assert.deepEqual(issues,[])
    proof[name]={width,height,cursors,actions:body.trace.actions,checks:body.checks,validated:body.validated}
    console.log('PASS',name,cursors,body.checks.map(c=>c.count))
  }catch(e){
    await shot('problem')
    throw e
  }finally{
    if(fs.existsSync(gate))fs.unlinkSync(gate)
    if(fs.existsSync(reader))fs.unlinkSync(reader)
    await ctx.close()
  }
}
async function main(){
  const b=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking','--no-first-run']})
  try{
    await check(b,'desktop',1440,990)
    await check(b,'mobile',390,844)
    fs.writeFileSync(path.join(dir,'browser.json'),JSON.stringify(proof,null,2))
  }finally{await b.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
