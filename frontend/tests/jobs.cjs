// 对本机生产包执行任务中心浏览器验收。用独立浏览器上下文，不复用历史 Cookie。
const {chromium}=require('playwright')
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const dir=process.env.SCADA_PROOF
const url=process.env.SCADA_URL || 'http://127.0.0.1:8765/'
if (!dir||!['127.0.0.1','localhost'].includes(new URL(url).hostname))throw Error('仅支持本机验收')
fs.mkdirSync(dir,{recursive:true})
async function check(browser,mobile){
  const tag=mobile?'mobile':'desktop'
  const ctx=await browser.newContext({locale:'zh-CN',viewport:mobile?{width:390,height:844}:{width:1440,height:940}})
  const page=await ctx.newPage()
  page.setDefaultTimeout(45000)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',route=>{
    if(new URL(route.request().url()).origin!==new URL(url).origin){errors.push('external');return route.abort()}
    return route.continue()
  })
  const button=name=>page.getByRole('button',{name,exact:true})
  const shot=async name=>{
    await page.mouse.move(2,2)
    await page.screenshot({path:path.join(dir,tag+'-'+name+'.png'),fullPage:true})
  }
  const center=async()=>{
    await page.goto(url)
    await page.locator('.metrics:visible,.joblist:visible').first().waitFor()
    if(!await page.locator('.joblist').isVisible())await button('任务中心').click()
    await page.locator('.joblist').waitFor()
  }
  const submit=async()=>{
    const req=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST')
    await page.locator('.submitjob').click()
    const reply=await req
    assert.equal(reply.status(),202)
    return (await reply.json()).task_id
  }
  await center()
  if(mobile)await button('当前选区').click()
  const task=await submit()
  if(!mobile){
    await button('取消任务').click()
    await button('继续任务').waitFor()
    await shot('cancelled')
    await button('继续任务').click()
    await button('取消任务').waitFor()
    await center()
    await page.locator('.jobdetail').getByText(task.slice(0,8),{exact:false}).first().waitFor()
    await page.waitForFunction(()=>document.querySelector('.jobrow.selected small:last-child')?.textContent?.replace(/\s/g,'')===
      document.querySelector('.summaryjob div:nth-child(2) b')?.textContent?.replace(/\s/g,''))
    await shot('running')
  }
  await page.locator('[data-testid=job-state]').filter({hasText:'已完成'}).waitFor()
  await page.getByRole('button',{name:/复核 [BC]-/}).first().waitFor()
  await shot('complete')
  const result=await page.evaluate(async task=>{
    const headers={'X-Thread-ID':sessionStorage.getItem('scada-thread')}
    const get=async p=>(await fetch('/api/jobs/'+task+p,{headers})).json()
    const job=await get(''), results=await get('/results')
    return {task:job.task_id,counts:job.counts,total:job.total,hit:job.cache_hits,comparable:results.comparable_files,
            width:document.documentElement.scrollWidth,viewport:innerWidth}
  },task)
  assert.equal(result.task,task)
  assert.equal(result.total,result.counts.completed)
  assert.equal(result.total,result.comparable)
  assert.ok(result.width<=result.viewport)
  if(!mobile){
    const second=await submit()
    assert.notEqual(second,task)
    await page.locator('.jobdetail h2').filter({hasText:second.slice(0,8)}).waitFor()
    await page.locator('[data-testid=job-state]').filter({hasText:'已完成'}).waitFor()
    await page.getByText('复用结果',{exact:true}).first().waitFor()
    result.cached=await page.getByText('复用结果',{exact:true}).count()
    assert.equal(result.cached,result.total)
    await shot('reused')
    await button('按文件').click()
    await page.locator('.selector summary').click()
    await page.locator('.selector label').filter({hasText:/^A-0\s/}).first().locator('input').check()
    await page.locator('.selector summary').click()
    const mixed=await submit()
    await page.locator('.jobdetail h2').filter({hasText:mixed.slice(0,8)}).waitFor()
    await page.getByText('状态未核实',{exact:true}).waitFor()
    await shot('restricted')
  }
  await page.getByRole('button',{name:/复核 [BC]-/}).first().click()
  await page.locator('.metrics').waitFor()
  await button('历史检测').click()
  await page.locator('.records').waitFor()
  assert.deepEqual(errors,[])
  await ctx.close()
  return result
}
async function run(){
  const browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking','--no-first-run']})
  try{
    const results={desktop:await check(browser,false),mobile:await check(browser,true)}
    fs.writeFileSync(path.join(dir,'jobs.json'),JSON.stringify(results,null,2),{flag:'wx'})
    console.log(JSON.stringify(results))
  }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
