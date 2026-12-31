// 只调用本机新入口。浏览器验证下载的 CSV、JSON 与图表、证据、问答是否同源。
const {chromium}=require('playwright')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const url=process.env.SCADA_URL || 'http://127.0.0.1:8765/'
const dir=process.env.SCADA_PROOF
if(!dir || !['127.0.0.1','localhost'].includes(new URL(url).hostname))throw Error('需要本机服务及本轮独立输出目录')
fs.mkdirSync(dir,{recursive:true})
const proof={}
async function check(browser,name,width,height){
  const context=await browser.newContext({viewport:{width,height},locale:'zh-CN',acceptDownloads:true})
  const page=await context.newPage()
  page.setDefaultTimeout(18000)
  const errors=[],calls=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{
    const req=route.request(),x=new URL(req.url())
    if(x.origin!==new URL(url).origin || (x.pathname.startsWith('/api/')&&!x.pathname.startsWith('/api/scada/')&&x.pathname!=='/api/threads')){
      errors.push(x.pathname)
      return route.abort()
    }
    return route.continue()
  })
  const byRole=text=>page.getByRole('button',{name:text,exact:true})
  const el=sel=>page.locator(sel)
  const click=text=>byRole(text).click()
  const done=async (route,act)=>{
    const pending=page.waitForResponse(r=>r.url().endsWith('/api/scada/'+route))
    await act()
    const res=await pending
    assert.ok(res.ok(),route+' returned '+res.status())
    const obj=await res.json()
    if(obj.trace)calls.push(...obj.trace.actions.map(a=>a.tool))
    if(obj.task_id && route!=='chat') await page.waitForSelector(route==='history'?'.records':'.metrics')
    await page.waitForTimeout(200)
    return obj
  }
  const shot=async tag=>{
    await page.mouse.move(1,1)
    await page.waitForTimeout(240)
    await page.screenshot({path:path.join(dir,name+'-'+tag+'.png'),fullPage:true})
  }
  const select=async uid=>done('analysis',()=>page.getByLabel('数据文件',{exact:true}).selectOption(uid))
  const ask=async question=>done('chat',async()=>{
    await el('input[aria-label="追问依据"]').fill(question)
    await click('发送')
  })
  const save=async (type,label)=>{
    const downloading=page.waitForEvent('download')
    await click(label)
    const f=await downloading,output=path.join(dir,name+'-evidence.'+type)
    await f.saveAs(output)
    return fs.readFileSync(output,'utf8')
  }
  const initial=await done('analysis',()=>page.goto(url))
  assert.equal(initial.scope.dataset_id,'C-1')
  assert.equal(await el('#comparable').innerText(),initial.counts.comparable.toLocaleString('en-US'))
  assert.equal(await el('.records').count(),0)
  assert.ok(!/Fusion|综合判断|合成示例/.test(await el('body').innerText()))
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  await shot('start')
  // 用真实时间带的水平手势取新范围，检查相同引用和完整明细。
  const band=el('canvas.timeline')
  await band.scrollIntoViewIfNeeded()
  const b=await band.boundingBox()
  const drag=await done('analysis',async()=>{
    await page.mouse.move(b.x+47+(b.width-64)*.07,b.y+57)
    await page.mouse.down()
    await page.mouse.move(b.x+47+(b.width-64)*.83,b.y+57,{steps:13})
    await page.mouse.up()
  })
  assert.ok(drag.counts.expected<initial.counts.expected)
  assert.ok(drag.values.windows.length>0)
  const focus=drag.values.windows[0]
  await click('定位 L1')
  assert.ok((await el('.selection').innerText()).includes(focus.evidence_id))
  const explanation=await done('chat',()=>click('为什么把这段标出来？'))
  assert.ok(explanation.citations.includes(focus.evidence_id))
  assert.deepEqual(explanation.scope,drag.scope)
  assert.match(await el('.messages').innerText(),/P10/)
  await el('.ref').first().click()
  if(name==='desktop')await shot('segment')
  const ans=await ask('同样的风速，这一段发电表现怎么样？')
  assert.equal(ans.task_id,drag.task_id)
  assert.ok(ans.answer.includes(drag.values.relative_gap.toFixed(4)+'%'))
  await el('.calls summary').click()
  for(const k of ['analyze_power_gap','summarize_operating_states','build_power_curve','read_scada_evidence']){
    assert.ok((await el('.calls').innerText()).includes(k))
  }
  await shot('linked')
  const summary=JSON.parse(await save('json','证据摘要'))
  const raw=(await save('csv','导出明细')).trim().split(/\r?\n/)
  const fields=raw.shift().split(',')
  assert.equal(raw.length,drag.counts.expected)
  const rows=raw.map(line=>Object.fromEntries(line.split(',').map((v,i)=>[fields[i],v])))
  assert.equal(rows[0].time,drag.scope.start)
  assert.equal(rows.filter(x=>x.window_id===focus.evidence_id).length,focus.samples)
  assert.ok(rows.every(x=>x.dataset_id===drag.scope.dataset_id && x.evidence_id===drag.evidence.P.evidence_id))
  const comp=rows.filter(x=>!x.reason)
  assert.equal(comp.length,summary.counts.comparable)
  const ratio=100*comp.reduce((s,x)=>s+(+x.reference)-(+x.power),0)/comp.reduce((s,x)=>s+(+x.reference),0)
  assert.ok(Math.abs(summary.values.relative_gap-ratio)<1e-9)
  assert.equal(await el('#relative').innerText(),(ratio>0?'+':'')+ratio.toFixed(2)+'%')
  assert.deepEqual(summary.scope,drag.scope)
  const gap=await select('C-36')
  assert.equal(await el('.messages article').count(),0)
  assert.ok((await ask('这里是不是停机了整整一天？')).answer.includes('缺测不能证明停机'))
  assert.equal(gap.counts.excluded.state_missing,144)
  assert.equal(gap.points.filter(p=>p.state==='missing'&&p.power!==null).length,0)
  const breakVisible=await band.evaluate(c=>{
    const ctx=c.getContext('2d'),a=ctx.getImageData(0,25,c.width,1).data
    let missing=0
    for(let i=0;i<a.length;i+=4)if(a[i]===235&&a[i+1]===239&&a[i+2]===243)missing++
    return missing>0
  })
  assert.ok(breakVisible)
  if(name==='desktop')await shot('gap')
  const switched=await select('C-58')
  assert.equal(switched.values.windows.length,0)
  assert.ok((await el('.detail').innerText()).includes('未发现'))
  const history=await done('history',()=>click('历史检测'))
  assert.equal(history.scope.event_id,'58')
  await ask('为什么离线结果和提前预警看起来不一致？')
  assert.match(await el('.records').innerText(),/19.38%/)
  assert.match(await el('.records').innerText(),/7 个小时窗口/)
  await shot('history')
  const h=await done('history',()=>page.getByLabel('历史事件').selectOption('49'))
  assert.equal(h.cards.get_early_warning.lead_days,null)
  assert.match((await ask('没预警说明设备一定正常吗？')).answer,/未检出不能证明设备正常/)
  await done('history',()=>page.getByLabel('历史事件').selectOption('36'))
  assert.match((await ask('数据间断能证明停机吗？')).answer,/144.*24.*不能证明停机/)
  const returned=await done('analysis',()=>click('出力分析'))
  assert.equal(returned.scope.dataset_id,'C-36')
  const a=await done('analysis',()=>page.getByLabel('风场',{exact:true}).selectOption('A'))
  assert.equal(a.coverage,null)
  assert.match(await el('.warning').innerText(),/状态定义未核实/)
  await click('历史检测')
  await page.getByText('缺少历史检测归档',{exact:true}).waitFor()
  assert.equal(await el('.records').count(),0)
  await done('analysis',()=>click('出力分析'))
  const other=await done('analysis',()=>page.getByLabel('风场',{exact:true}).selectOption('B'))
  assert.ok(other.counts.comparable>0)
  await done('analysis',()=>page.getByLabel('机组',{exact:true}).selectOption(other.scope.asset_id))
  assert.equal(await el('.messages article').count(),0)
  assert.deepEqual(errors,[])
  proof[name]={viewport:{width,height},scope:drag.scope,task_id:drag.task_id,comparable:comp.length,
    csv_ratio:ratio,window:focus,answer:ans.answer,segment_answer:explanation.answer,
    actions:[...new Set(calls)],externalRequests:0,gapRendered:breakVisible}
  await context.close()
  console.log('PASS',name,drag.task_id,comp.length,ratio)
}
async function run(){
  const browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking','--no-first-run']})
  try{
    await check(browser,'desktop',1440,950)
    await check(browser,'mobile',390,844)
    fs.writeFileSync(path.join(dir,'browser.json'),JSON.stringify(proof,null,2))
  }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
