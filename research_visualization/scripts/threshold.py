"""只使用已保存的分数与校准候选值。先复现逐窗原判，再离线改变全局门槛。"""
from .early import *

def replay(t,s,r,threshold):
    flags=(s.smoothed_reconstruction_error>threshold)&(s.local_sensor_exceedance_count>=r.minimum_local_sensor_count)
    ids=np.flatnonzero(flags.rolling(int(r.persistence_lookback_windows)).sum()>=r.persistence_min_positive)
    out=np.zeros(len(t),bool)
    onsets=[]
    # 相邻时间最多相隔 2 小时空档加 1 小时步长。首末跨度另加一小时窗口。
    if len(ids):
        for g in np.split(ids,np.flatnonzero(np.diff(t[ids])>np.timedelta64(3,'h'))+1):
            if (t[g[-1]]-t[g[0]])/np.timedelta64(1,'h')+1>=r.minimum_episode_hours:
                onsets.append(t[g[0]])
                out[g[0]:g[-1]+1]=True
    ref=pd.Timestamp(r.interval_start)
    pre=any(ref-pd.Timedelta('30D')<=v<ref for v in onsets)
    inside=(t>=ref)&(t<=pd.Timestamp(r.interval_end))
    return out,pre,bool(out[inside].any())

def threshold():
    rows=[];scores=[];files=[AET,next((ROOT/'scripts/autoencoder_early_warning').glob('train*improved.py'))]
    for r in csv(AET).itertuples():
        p=AE/f'event_{r.event_id}_{r.label}'
        w=p/'window_scores.csv';c=p/'threshold_calibration_candidates.csv'
        files.extend([w,c]);s=csv(w);t=pd.DatetimeIndex(s.window_end)
        pred,pre,inside=replay(t,s,r,r.threshold)
        assert np.array_equal(pred,s.confirmed_warning) and pre==r.pre_interval_warning_detected and (r.label!='normal' or inside!=r.normal_interval_clean),r.event_id
        scores.append(s[['event_id','label','window_end','phase','smoothed_reconstruction_error','threshold','score_ratio']])
        for _,v in csv(c).iterrows():
            _,pre,inside=replay(t,s,r,v.threshold)
            rows.append(dict(event_id=r.event_id,label=r.label,q=v['quantile'],threshold=v.threshold,pre=pre,inside=inside))
    d=pd.DataFrame(rows);summ=d[d.label=='anomaly'].groupby('q').pre.mean().rename('recall').to_frame()
    summ['fpr']=d[d.label=='normal'].groupby('q').inside.mean()
    assert d.groupby('q').size().eq(len(scores)).all()
    print(summ,flush=True)
    def draw(z):
        f=start('18',z,'改变预警门槛，召回和误报如何变化？' if z else 'How calibration thresholds affect warning performance',
        '固定各事件的局部阈值与持续性规则   /   仅替换全局校准分位数   /   58 个事件回放' if z else '58-event replay    /    Local thresholds and persistence fixed    /    Only the global score quantile varies',
        '补充性历史敏感性分析，未据此重新选参。召回按异常前 30 天，误报按正常标注窗口内预警。' if z else 'Post hoc sensitivity analysis, no retuning. Recall uses the preceding 30 days. False positives use normal labelled intervals.')
        ax=axis(f,.121,.212,.77,.426);x=np.arange(len(summ))
        ax.set_xticks(x,[f'{q*100:g}%' for q in summ.index]);ax.set_ylim(0,1)
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.set_xlabel('全局阈值的验证集分位数' if z else 'Validation quantile for the global threshold')
        ax.set_ylabel('事件比例' if z else 'Event fraction')
        for i,(k,c) in enumerate([('recall',TEAL),('fpr',ORANGE)]):
            ax.plot(x,summ[k],'-o',color=c,lw=2,ms=10 if not i else 5,label=(['30 天召回率','正常区间误报率'] if z else ['30-day recall','Normal-interval FPR'])[i])
            for j,v in enumerate(summ[k]):ax.text(j,v+(.052 if not i else -.075),f'{v:.1%}',color=c,ha='center',va='center',weight='bold')
        ax.legend(loc='lower center',bbox_to_anchor=(.5,1),ncol=2)
        return f
    chart('18_thresholds',d.merge(summ,on='q'),files,'以每个事件保存的候选阈值回放。先逐窗比对原 confirmed_warning，再按同分位数分别统计异常前召回与正常区间误报。',f'召回范围 {summ.recall.min():.1%} 至 {summ.recall.max():.1%}，误报范围 {summ.fpr.min():.1%} 至 {summ.fpr.max():.1%}。','新增的敏感性分析，回看与验证期可能重叠，不能用于测试集选参。','解释为什么不能只追求高召回。',draw)
    t=pd.concat(scores)
    def dist(z):
        f=start('17',z,'按各自阈值归一化的重构误差分布' if z else 'Reconstruction error relative to each event threshold',
        f'{len(t):,} 个窗口，按所属事件标签分组   /   对数横轴' if z else f'{len(t):,} windows grouped by parent event label    /    Logarithmic horizontal axis',
        '比值大于 1 表示超过全局门槛，确认预警还需满足局部超限和持续性要求。事件标签不等于窗口标签。' if z else 'Ratios above one exceed the global threshold. Local and persistence checks still apply. Event labels are not window labels.')
        ax=axis(f,.106,.214,.811,.445)
        assert t.score_ratio.min()>0
        bins=np.geomspace(t.score_ratio.min(),t.score_ratio.max(),64)
        for k,c,nm in [('normal',BLUE,'正常事件' if z else 'Normal events'),('anomaly',ORANGE,'异常事件' if z else 'Anomalous events')]:
            v=t.loc[t.label==k,'score_ratio'];ax.hist(v,bins=bins,weights=np.ones(len(v))/len(v),histtype='step',lw=2.1,color=c,label=f'{nm}  (n={len(v):,})')
        ax.axvline(1,color=TEAL,lw=1.6,ls='--',label='全局阈值' if z else 'Global threshold')
        ax.set_xscale('log');ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.set_xlabel('平滑重构误差 / 全局阈值' if z else 'Smoothed reconstruction error / global threshold')
        ax.set_ylabel('组内窗口占比' if z else 'Fraction of group per bin');ax.legend(loc='lower center',bbox_to_anchor=(.5,1),ncol=3,fontsize=10)
        return f
    chart('17_error_distribution',t,[AET,*files[2::2]],'每个窗口按所属事件组归一化频率，横轴为原始 score_ratio。','两个事件组的误差分布重叠，仅超阈值不足以确认故障。','重叠窗口有依赖，按组展示不能解释为独立概率。','先说明阈值归一化，再解释局部和持续性筛选。',dist)
