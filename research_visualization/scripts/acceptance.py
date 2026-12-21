from .fusion import *
def acceptance():
    r=read(result);s=r['stats'];n=s['events'];checks=r['tests'];total=sum(t['tests'] for t in checks)
    assert r['ok'] and all(t['ok'] and not t['skipped'] and not t['failed'] for t in checks)
    # 同文探测与按编号或标题核对是两项不同的实验，分别读取记录。
    record=dev.read_text(encoding='utf-8-sig')
    raw,eligible,old=map(int,re.search(r'(\d+) 条资料中 (\d+) 条得到 Gate 通过，旧版只对其中 (\d+) 条',record).groups())
    kb=int(re.search(r'通过 Gate 后验收 (\d+) 个片段',record).group(1))
    new=int(re.search(r'新协议对 (\d+) 条全部完成编号往返',record).group(1))
    tests=r['retrieval'];hits=sum(t['expected'] in t['actual'] and t['first_pass'] and t['fusion_equal'] and t['bindings_valid'] for t in tests)
    names=['Automated tests','Knowledge checks','Legacy','Structured','Fusion consistency','Retrieval integration','Old options','selection_v2']
    d=pd.DataFrame(dict(check=names,passed=[total,kb,s['legacy']['first_pass'],s['structured']['first_pass'],sum(s[k]['fusion_equal'] for k in ['legacy','structured']),hits,old,new],total=[total,raw,n,n,n*2,len(tests),eligible,eligible]))
    def draw(z):
        f=start('12',z,'离线验收与知识选项覆盖' if z else 'Offline validation and knowledge option coverage',
        'Offline / Mock    ·    Evidence Gate 与来源核验    ·    selection_v2 选择证据，本地渲染事实' if z else 'Offline / Mock    ·    Evidence Gate and source checks    ·    selection_v2 with local fact rendering',
        '同文探测只统计通过 Gate 的资料。Fusion 一致性不表示预测准确率，这些结果也不代表在线 API 成功率。' if z else 'The probe uses Gate-eligible items only. Fusion consistency is not prediction accuracy. No live API success rate is measured.')
        label(f,.055,.675,'A    独立验收项目' if z else 'A    Validation checks')
        label(f,.575,.675,'B    同一批正文探测' if z else 'B    Matched text probes')
        nm=['自动化测试','全库知识核验','Legacy 事件回归','Structured 事件回归','Fusion 一致性','检索联调'] if z else names
        for i in range(6):
            y=.59-.08*i
            box(f,.055,y-.032,.454,.065,PALE if not i%2 else '#F7F9FA')
            text(f,.069,y,nm[i],11.5);text(f,.495,y,f'{d.passed[i]}  /  {d.total[i]}',12,TEAL,'bold','right')
        ax=axis(f,.632,.208,.285,.384);ax.set_ylim(0,1.24);ax.set_yticks([0,.25,.5,.75,1]);ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.bar([0,1],[old/eligible,new/eligible],color=[BLUE,TEAL],width=.55)
        ax.set_xticks([0,1],['旧版' if z else 'Earlier','selection_v2'])
        ax.set_ylabel('知识选项覆盖率' if z else 'Option coverage')
        for i,y in enumerate([old,new]):ax.text(i,y/eligible+.055,f'{y}/{eligible}',weight='bold',ha='center',fontsize=13)
        return f
    chart('12_acceptance',d,[result,pair,dev,AC/'RESULTS.md'],'测试总数来自两套测试。事件回归按首次通过数，融合按两种模式累计，联调要求路由、来源和融合同时通过。',f'自动化 {total} 项通过，按编号或标题核验 {kb} 条。相同正文探测的选项覆盖从 {old}/{eligible} 提高到 {new}/{eligible}。','不同检验分母不能相加，未评价真实 DeepSeek 成功率。','解释 Gate 仍会拒绝不适用资料，编号往返与来源校验如何配合。',draw)
    replay=AC/'replay.json';meta=read(replay)
    log=ROOT/'.agent_logs'/(meta['run_id']+'.jsonl')
    rows=[]
    for line in log.read_text(encoding='utf-8-sig').splitlines():
        v=json.loads(line)
        if v['run_id']==meta['run_id']:
            rows.append([v['step_number'],v['node_name'],v['tool_name'],v['execution_time_ms']])
    trace=pd.DataFrame(rows,columns=['step','node','tool','ms'])
    bad={r['step']:r['code'] for r in meta['validation_history']};trace['rejection']=trace.step.map(bad)
    sel=trace[trace.node.str.startswith('llm_')|trace.tool.notna()|trace.node.isin(['validate_answer','local_report'])]
    def path(z):
        f=start('19',z,'一次历史调用如何触发报告降级' if z else 'How a historical Agent run reached local fallback',
         f"DeepSeek   /   {meta['run_id'][:8]}   /   "+('按执行顺序列出关键节点，横轴为对数刻度' if z else 'Selected nodes in execution order, logarithmic time axis'),
         '旧协议历史记录。两次知识声明均未通过语义校验，原始回答未保存。本次绘图没有发起 API 请求。' if z else 'Earlier protocol. Both knowledge claims failed semantic validation. Original response unavailable. No new API calls.')
        ax=axis(f,.304,.197,.617,.503,'x')
        y=np.arange(len(sel));ax.set_xscale('log');ax.set_xlim(.025,27000)
        ax.set_yticks(y,[f'{r.step:02}    {r.tool if pd.notna(r.tool) else r.node}' for r in sel.itertuples()])
        ax.invert_yaxis();ax.set_xlabel('节点耗时（毫秒，对数刻度）' if z else 'Node duration (ms, log scale)')
        for i,r in enumerate(sel.itertuples()):
            c=RED if r.step in bad else TEAL if pd.notna(r.tool) else BLUE
            ax.hlines(i,.025,r.ms,color=c,lw=2.2);ax.scatter(r.ms,i,color=c,s=48)
            ax.text(r.ms*1.33,i,f'{r.ms:,.2f}'+('   unsupported_claim' if r.step in bad else ''),va='center',fontsize=10,color=c,weight='bold')
        return f
    chart('19_agent_trace',trace,[log,replay,dev],'仅抽取历史节点名、顺序、工具名、耗时与拒绝代码。CSV 保留完整节点序列。','两次工具成功，报告在第 17 和 19 步校验失败，转入本地报告。','只代表一次历史真实调用，原始声明不可恢复。','用红色节点区分工具成功、报告失败和规则兜底。',path)
