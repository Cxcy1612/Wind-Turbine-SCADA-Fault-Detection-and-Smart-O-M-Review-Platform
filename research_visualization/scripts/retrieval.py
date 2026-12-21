from .models import *
def retrieval():
    summary=RAG/'summary.json'
    v=read(summary)
    names={'A':'BM25','B':'Dense','C':'Hybrid RRF','E':'Weighted RRF','weighted_expand':'Weighted + expansion','D':'Hybrid + reranker','F':'Dynamic routing'}
    codes=['A','B','C','E','E+','D','F'];rows=[];points=[]
    for code,(key,nm) in zip(codes,names.items()):
        a=v['arms'][key]['miss']
        rows.append(dict(code=code,model=nm,**a['raw'],mean_ms=a['mean_ms'],p95_ms=a['p95_ms'],calls=a['calls']))
        for q in read(RAG/(key+'.json'))['miss']:
            ids=set(q['candidate_ids'])
            if ids and not q['ood']:
                hits=ids.intersection(q['raw'][:5])
                points.append(dict(code=code,id=q['id'],question=q['query'],iteration=q['iteration'],recall=len(hits)/len(ids),
                    candidates=' | '.join(sorted(ids)),missing=' | '.join(sorted(ids-hits)),top5=' | '.join(q['raw'][:5])))
    d=pd.DataFrame(rows).set_index('code',drop=False);qdf=pd.DataFrame(points)
    table=qdf.pivot_table(index='code',columns='id',values='recall').loc[codes,['dev1','dev2','dev3','dev4','dev5','P02','P03']]
    assert not v['test_scored'] and np.allclose(table.mean(axis=1),d['Recall@5']) and d.calls.nunique()==1
    files=[summary,*[RAG/(k+'.json') for k in names]]
    fields=['Recall@5','Precision@5','NDCG@5','MRR@5']
    def scores(z):
        f=start('09',z,'加权融合配合查询扩展，候选召回率最高' if z else 'Query expansion improves weighted rank fusion',
        '探索性对比   /   7 个有候选的问题   /   Gate 前 Top 5   /   加权融合本身未提高召回' if z else 'Exploratory    /    Seven queries with candidate IDs    /    Raw top five, before the evidence gate',
        '开发与探测问题的候选文档未经独立标注。颜色越深数值越高，仅用于比较当前样本。' if z else 'Development and probe queries with unreviewed candidate IDs. Darker cells indicate higher scores. No held-out test scores.')
        return matrix(f,d[fields],d.model,fields,(.294,.144,.632,.493),'rag')
    chart('09_retrieval',d,files,'同一批 7 个带候选的问题，比较原始 Top 5，另 3 个无关问题不计入排序分数。',f"BM25 召回 {d.at['A','Recall@5']:.1%}，加权加扩展为 {d.at['E+','Recall@5']:.1%}，精确率 {d.at['E+','Precision@5']:.1%}，NDCG {d.at['E+','NDCG@5']:.3f}。",'候选相关文档未经独立审核，开发与探测问题仅用于探索。','先比较 C 与 E，再说明 E+ 的额外变化来自扩展。',scores)
    slow=d.at['D','mean_ms'];fast=d.at['F','mean_ms']
    def timing(z):
        f=start('10',z,f'动态路由将平均检索耗时从 {slow:.0f} ms 降至 {fast:.0f} ms' if z else f'Dynamic routing reduces mean retrieval time from {slow:.0f} to {fast:.0f} ms',
         '与全量重排对比   /   每组 10 个问题 × 3 次   /   预热后缓存未命中   /   横轴为对数刻度' if z else 'Versus full hybrid reranking    /    10 queries × 3 runs per method    /    Warm process, cache misses, log scale',
         '耗时不含模型冷启动与 Agent 其余步骤。纵轴为 7 个有候选问题的探索性召回率。' if z else 'Retrieval only, excluding model loading and other agent steps. Exploratory recall uses the seven queries with candidate IDs.')
        ax=axis(f,.112,.205,.463,.479,'both');ax.set_xscale('log');ax.set_xlim(5,1750);ax.set_ylim(.66,1.01)
        ax.yaxis.set_major_formatter(PercentFormatter(1));ax.set_xticks([10,30,100,300,1000],['10','30','100','300','1000']);ax.minorticks_off()
        ax.set_xlabel('平均检索耗时 (ms)' if z else 'Mean retrieval latency (ms)');ax.set_ylabel('Recall@5')
        ax.annotate('',xy=(fast,d.at['F','Recall@5']),xytext=(slow,d.at['D','Recall@5']),arrowprops=dict(arrowstyle='->',lw=1.5,color=SLATE,shrinkA=8,shrinkB=8))
        for j,(code,row) in enumerate(d.iterrows()):
            c=TEAL if code in ['F','E+'] else ORANGE if code=='D' else BLUE
            x=row.mean_ms;y=row['Recall@5']
            ax.scatter(x,y,s=98,c=c,edgecolors='white',zorder=4)
            ax.annotate(code,(x,y),xytext=({'C':-10,'E':10}.get(code,0),9),textcoords='offset points',ha='center',weight='bold',color=c)
            yy=.606-j*.068
            text(f,.61,yy,code,11,c,'bold');text(f,.647,yy,row.model,10.6);text(f,.937,yy,f'{x:,.1f}',11,c,'bold','right')
        text(f,.61,.68,'方法' if z else 'Method',11,SLATE,'bold');text(f,.937,.68,'ms',11,SLATE,'bold','right')
        return f
    chart('10_latency',d,files,'横轴为每组预热后 30 次未命中缓存检索的均值，纵轴为有候选问题的召回。',f'全量重排 {slow:.2f} ms，动态路由 {fast:.2f} ms，两者样本召回均为 {d.at["F","Recall@5"]:.1%}。','包含 3 个无关问题的耗时，不能当作冷启动、完整 Agent 时延或生产 SLA。','把速度对比与最高召回的方案分开讲。',timing)
    def errors(z):
        f=start('20',z,'哪些问题最容易漏掉候选文档？' if z else 'Which queries miss candidate documents?',
        '颜色越浅，候选召回越低   /   每格按同一问题的三次结果取平均' if z else 'Light cells indicate lower candidate recall    /    Three runs averaged per query',
        '仅比较有候选的探索性问题。未命中候选文档不能证明返回内容错误。' if z else 'Unreviewed candidates only. Missing a proposed document is not equivalent to returning an incorrect explanation.')
        cats=['RMS 电压','编号','不平衡','误差排名','连续零值','二相波动','模型冲突'] if z else ['RMS','Sensor ID','Imbalance','AE rank','Zeros','Phase 2','Conflict']
        return matrix(f,table,d.model,cats,(.269,.144,.674,.49),'percent')
    chart('20_query_gaps',qdf,files,'逐题用返回文档与候选集合的交集计算 Recall@5。CSV 保留问题、候选、遗漏文档与原始排名。',f'平均覆盖较低的问题为 {table.mean().idxmin()}，可优先复核该问题的候选集。','不同题目候选数少，单个文档变动会显著影响比率。','选取浅色格说明失败分析，并回到 CSV 核查。',errors)
