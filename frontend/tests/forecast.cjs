// 真实 Edge、隔离服务、真实 SCADA，测试不注入页面数据。
const {chromium}=require('playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const [url,out]=process.argv.slice(2)
assert.equal(new URL(url).hostname,'127.0.0.1')
const proof={}
async function check(browser,name,width,height){
  const page=await browser.newPage({viewport:{width,height},locale:'zh-CN'})
  page.setDefaultTimeout(55000)
  const issues=[],requests=[],snapshots=[]
  const hit=text=>page.getByRole('button',{name:text,exact:true}).click()
  const ready=text=>page.getByRole('button',{name:text,exact:true}).waitFor()
  const response=term=>page.waitForResponse(r=>r.url().endsWith(term)&&r.status()===200).then(r=>r.json())
  async function shot(label){
    await page.mouse.move(1,1)
    await page.evaluate(()=>scrollTo(0,0))
    const w=await page.evaluate(()=>document.documentElement.scrollWidth)
    assert.ok(w<=width+1,'width '+w+' > '+width)
    await page.screenshot({path:path.join(out,name+'-'+label+'.png'),fullPage:true})
  }
  page.on('pageerror',err=>issues.push(err.message))
  page.on('request',req=>{
    const u=new URL(req.url())
    if(u.origin!==new URL(url).origin)issues.push(u.hostname)
    if(u.pathname.startsWith('/api/'))requests.push(u.pathname)
  })
  try{
    await page.goto(url)
    await page.locator('.filters').waitFor()
    await hit('历史检测')
    await page.locator('.record-metrics').first().waitFor()
    requests.length=0
    await hit('历史盲回放')
    await ready('预测未来一小时')
    await page.getByLabel('回放文件').selectOption('C-1')
    await ready('预测未来一小时')
    const freeze=async()=>{
      const p=response('/forecast/freeze')
      await hit('预测未来一小时')
      await ready('揭晓实测')
      const f=await p
      assert.ok(!/"(?:actual|scores|truth|archive|actuals|event_label)"/.test(JSON.stringify(f)))
      assert.ok(!requests.some(x=>/scada|batches|history|points|quality|results|\/events$/.test(x)&&!x.includes('/jobs/')))
      return f
    }
    const p=await freeze()
    snapshots.push(p.history.t)
    assert.equal(p.scope.asset_id,'53')
    for(const row of p.points){
      assert.ok((await page.locator('.m3table').textContent()).includes(row.ridge.toFixed(6)))
    }
    await hit('三个时距预测多少？')
    const answer=await page.locator('.m3reply').innerText()
    assert.ok(p.points.every(pt=>answer.includes(pt.ridge.toFixed(6))))
    await shot('blind')
    await page.reload()
    await ready('揭晓实测')
    await page.getByText(p.forecast_id.slice(0,12),{exact:true}).waitFor()
    const reveal=response('/reveal')
    await hit('揭晓实测')
    const r=await reveal
    await ready('复核误差')
    assert.equal(r.forecast_id,p.forecast_id)
    await hit('复核误差')
    const text=await page.locator('.m3reply').innerText()
    const grid=await page.locator('.m3table').textContent()
    for(const v of r.scores){
      assert.ok(text.includes(v.ridge_ae.toFixed(6)) && grid.includes(v.actual.toFixed(6)))
    }
    await shot('reveal')
    await page.locator('.tool-detail summary').click()
    await page.getByText('reveal_forecast_actuals',{exact:true}).waitFor()
    await shot('tools')
    requests.length=0
    await hit('前移十分钟')
    await ready('预测未来一小时')
    assert.equal(await page.locator('.m3reply').count(),0)
    assert.equal(await page.getByText('基线误差',{exact:true}).count(),0)
    const q=await freeze()
    assert.ok(q.history.t<p.history.t && q.forecast_id!==p.forecast_id)
    assert.ok(!requests.some(x=>x.endsWith('/reveal')||x.includes(p.forecast_id)))
    snapshots.push(q.history.t)
    await shot('rewind')
    await page.getByLabel('回放文件').selectOption('C-36')
    await ready('预测未来一小时')
    const atTime=async t=>{
      const req=response('/forecast/window')
      await page.getByLabel('截止时刻').fill(t)
      await page.getByLabel('截止时刻').blur()
      return req
    }
    const gap=await atTime('2016-08-21T00:00')
    assert.equal(gap.history.values.at(-1),null)
    assert.ok(await page.getByRole('button',{name:'预测未来一小时'}).isDisabled())
    const right=await atTime('2016-08-22T00:00')
    assert.equal(right.history.observed,1)
    const base=await freeze()
    assert.ok(base.points.every(pt=>pt.ridge===null))
    await shot('gap')
    if(name==='desktop'){
      await page.getByRole('link',{name:'批量回测'}).click()
      await ready('运行全部合格文件')
      await hit('运行全部合格文件')
      await page.getByRole('button',{name:'取消任务'}).waitFor()
      await hit('取消任务')
      await ready('继续计算')
      await hit('继续计算')
      await page.reload()
      await page.getByRole('button',{name:'请助手复核评分'}).waitFor({timeout:180000})
      await hit('请助手复核评分')
      const reply=await page.locator('.m3reply').innerText()
      const batch=JSON.parse(fs.readFileSync(path.join(out,'summary.json'),'utf8'))
      const cards=await page.locator('.m3cards').innerText()
      for(const v of batch.overall){
        const pct=(v.macro*100).toFixed(2)+'%'
        assert.ok(reply.includes(pct)&&cards.includes(pct)&&reply.includes(String(v.common)))
      }
      for(const h of [10,30,60]){
        await page.getByLabel('时距',{exact:true}).selectOption(String(h))
        const contents=await page.locator('.m3table').innerText()
        for(const a of batch.assets.filter(a=>a.horizon===h)){
          assert.ok(contents.includes(a.ridge_mae.toFixed(6)) && contents.includes(a.baseline_rmse.toFixed(6)))
        }
      }
      await shot('backtest')
      proof.evaluation={reply,verified:batch.assets.length}
    }
    await page.getByRole('link',{name:'历史回顾'}).click()
    await page.locator('.filters').waitFor()
    await hit('历史检测')
    await page.locator('.record-metrics').first().waitFor()
    assert.deepEqual(issues,[])
    proof[name]={width,height,snapshots,forecast:p,revealed:r,errors:issues}
    console.log('PASS',name,snapshots)
  }catch(e){
    console.log((await page.locator('body').innerText()).slice(0,540),issues)
    await page.screenshot({path:path.join(out,name+'-failure.png'),fullPage:true})
    throw e
  }finally{await page.close()}
}
;(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true})
  try{
    await check(browser,'desktop',1440,990)
    await check(browser,'mobile',390,844)
    fs.writeFileSync(path.join(out,'browser.json'),JSON.stringify(proof,null,2))
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
