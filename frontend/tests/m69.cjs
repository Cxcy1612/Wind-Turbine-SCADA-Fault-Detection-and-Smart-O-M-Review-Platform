// 只在测试脚本启动的隔离 SQLite 服务内点击批准。
const {chromium}=require('playwright')
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict')
const [url,out]=process.argv.slice(2)
assert.equal(process.env.ISOLATED_REVIEW_TEST,url)
assert.equal(new URL(url).hostname,'127.0.0.1')
async function exercise(browser,name,width,height){
 const p=await browser.newPage({viewport:{width,height},locale:'zh-CN'})
 p.setDefaultTimeout(55000)
 const issues=[]
 p.on('pageerror',e=>issues.push(e.message))
 p.on('response',r=>{if(r.status()>=400)issues.push(r.status()+r.url())})
 p.on('dialog',d=>d.accept())
 const visit=m=>p.goto(url+'?mode='+m)
 const hit=n=>p.getByRole('button',{name:n,exact:true}).click()
 const show=t=>p.getByText(t,{exact:false}).last().waitFor()
 const snap=async m=>{
  await p.screenshot({path:path.join(out,name+'-'+m+'.png')})
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true,m+' overflow')
 }
 try{
  await visit('review')
  await p.locator('main select').nth(1).selectOption('multi')
  const [accepted]=await Promise.all([p.waitForResponse(r=>r.url().endsWith('/review/jobs')),hit('开始复核')])
  assert.equal((await accepted.json()).plan.architecture,'multi')
  await show('证据定位')
  assert.equal(await p.locator('tbody tr').count(),7)
  await p.evaluate(()=>scrollTo(0,0));await snap('review')
  await p.locator('tbody button').last().click()
  await snap('report')
  for(const ext of ['HTML','PDF','CSV']){
   const [file]=await Promise.all([p.waitForEvent('download'),hit(ext)])
   assert.ok(fs.statSync(await file.path()).size>100)
  }
  await hit('申请人工复核');await show('draft_review')
  await visit('approvals');await show('确认批准并创建本地工单')
  await hit('退回补充');await show('退回补充 ·')
  await p.getByPlaceholder('补充说明或审批意见').fill('隔离验收，补充核对历史区间')
  await hit('补充并重新送审');await show('确认批准并创建本地工单')
  await snap('approve');await hit('确认批准并创建本地工单');await show('create_review_order')
  await visit('orders');await show('归档本地记录');await snap('orders')
  await hit('归档本地记录');await show('已归档 ·')
  await visit('traces');await p.locator('.otrace summary').first().click()
  await snap('trace')
  await visit('reports');await show('证据定位')
  await visit('models');await p.locator('tbody tr').first().waitFor()
  await snap('models')
  await p.locator('main select').first().selectOption('unseen')
  await p.locator('main select').nth(2).selectOption('temperature')
  await p.locator('tbody tr').first().waitFor()
  await snap('virtual')
  assert.deepEqual(issues,[])
  console.log(name,'PASS')
 }catch(e){console.error(issues,(await p.locator('body').innerText()).slice(0,700));await p.screenshot({path:path.join(out,name+'-failure.png')});throw e}
 finally{await p.close()}
}
;(async()=>{
 const b=await chromium.launch({channel:'msedge',headless:true})
 try{await exercise(b,'desktop',1460,950);await exercise(b,'mobile',390,844)}finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
