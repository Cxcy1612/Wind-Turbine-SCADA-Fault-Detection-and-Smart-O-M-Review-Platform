from .style import *

def original(e):return RAW/f'Wind Farm C/datasets/{e}.csv'
def raw(e):
    # 保留原时间戳。补齐时间索引只生成 NaN，避免折线连接缺测区间。
    p=original(e)
    cols=['time_stamp','power_6_avg','sensor_7_avg','sensor_8_avg','sensor_18_avg','sensor_90_std','sensor_139_std','sensor_140_avg','sensor_140_std','sensor_144_avg']
    if e==31:cols.append('sensor_75_avg')
    cache=BASE/f'.cache/raw_C_{e}.csv'
    if os.getenv('FIG_REFRESH') or not cache.exists() or cache.stat().st_mtime_ns<p.stat().st_mtime_ns:
        pd.read_csv(p,sep=';',usecols=cols).to_csv(cache,index=False)
    return csv(cache)[cols].assign(time_stamp=lambda d:pd.to_datetime(d.time_stamp)).set_index('time_stamp').sort_index().asfreq('10min')
def days(x,ref):return (pd.to_datetime(x)-ref)/pd.Timedelta('1D')
AET=AE/'all_turbines_event_results.csv'
def early():
    t=csv(AET)
    p=AE/'event_70_anomaly'
    w=p/'window_scores.csv'; ep=p/'warning_episodes.csv'
    r=t.loc[t.event_id.eq(70)].iloc[0]
    b=csv(ep).query("episode_phase=='pre_interval'").iloc[0]
    on,off,ref=map(pd.Timestamp,[b.episode_start,b.episode_end,r.interval_start])
    lead=days(ref,on)
    assert b.dominant_top_sensor=='sensor_139_std' and np.isclose(lead,r.lead_time_days) and pd.Timestamp(r.normal_validation_end)<on
    s=csv(w);s.index=pd.to_datetime(s.window_end)
    s=s.loc[ref-pd.Timedelta(days=14):ref+pd.Timedelta(days=2)]
    v=raw(70).loc[ref-pd.Timedelta(days=14):ref+pd.Timedelta(days=2),b.dominant_top_sensor]
    d=pd.concat([v,s[['reconstruction_error','smoothed_reconstruction_error','threshold','confirmed_warning']]],axis=1)
    d.index.name='timestamp';d['days_from_reference']=days(d.index,ref)
    d['episode']=d.index.to_series().between(on,off);d['reference']=ref
    def draw(z):
        f=start('06',z,f'ConvAE 在事件参考时刻前 {lead:.2f} 天首次预警' if z else f'ConvAE warning precedes the event by {lead:.2f} days',
         f'C 场   /   机组 {r.asset_id}   /   事件 {r.event_id}      首次预警 {on:%Y-%m-%d %H:%M}      事件起点 {ref:%Y-%m-%d %H:%M}' if z else f'Farm C    /    Turbine {r.asset_id}    /    Event {r.event_id}        First warning   {on:%Y-%m-%d %H:%M}         Reference   {ref:%Y-%m-%d %H:%M}',
         '橙色阴影为已确认预警段，红虚线为标注起点。首个预警在验证期结束后，电压波动不能单独证明故障。' if z else 'Shading marks the confirmed episode after validation. The dashed red line marks the reference, not a confirmed failure mechanism.')
        for i,(y,h) in enumerate([(.54,.155),(.30,.178),(.192,.082)]):
            a=axis(f,.175,y,.762,h)
            a.set_xlim(-14,2);a.set_xticks(np.arange(-14,3,2))
            a.axvspan(-lead,days(off,ref),color='#FCE6CC',zorder=0)
            a.axvline(0,color=RED,lw=1.5,ls='--')
            if i<2:a.tick_params(labelbottom=False);a.yaxis.set_major_locator(MaxNLocator(3))
            if i==0:
                a.plot(days(v.index,ref),v,color=BLUE,lw=1)
                text(f,.053,y+h/2,'A   一相电压\n     标准差 (V)' if z else 'A   Phase 1\n     voltage SD (V)',10,DARK,'bold')
                a.set_yscale('symlog',linthresh=125,linscale=1.6)
                a.set_yticks([0,100,1000,9000],['0','100','1k','9k'])
                a.tick_params(labelsize=9)
                a.text(.79,.80,'10 分钟   /   125 V 以上对数刻度' if z else '10 min   /   Log scale above 125 V',color=BLUE,ha='right',transform=a.transAxes)
            if i==1:
                x=days(s.index,ref)
                a.plot(x,s.reconstruction_error,c='#91ACBE',lw=1,label='原始误差' if z else 'Raw error')
                a.plot(x,s.smoothed_reconstruction_error,c=TEAL,lw=1.7,label='平滑误差' if z else 'Smoothed error')
                a.plot(x,s.threshold,color=ORANGE,lw=1.3,ls='--',label=('阈值 ' if z else 'Threshold ')+f'{r.threshold:.3f}')
                a.legend(ncol=3,loc='lower center',bbox_to_anchor=(.54,.965),borderaxespad=0,fontsize=10)
                text(f,.053,y+h/2,'B   重构误差\n     模型尺度' if z else 'B   Recon. error\n     model units',10,DARK,'bold')
            if i==2:
                a.set_yticks([]);a.set_ylim(0,1)
                a.axvspan(-lead,days(off,ref),.1,.85,color=ORANGE)
                a.annotate('',xy=(0,.44),xytext=(-lead,.44),arrowprops=dict(arrowstyle='<->',color=DARK,lw=1.4))
                a.text(-lead/2,.47,f'{lead:.2f} '+('天' if z else 'days'),ha='center',va='center',backgroundcolor='white',weight='bold')
                text(f,.053,y+h/2,'C   预警段' if z else 'C   Warning',10,DARK,'bold')
                a.set_xlabel('相对事件起点的时间（天）' if z else 'Time from event reference (days)')
        return f
    chart('06_warning_case',d.reset_index(),[original(70),AET,w,ep],'高压侧一相电压标准差、原始与平滑误差、模型阈值以及确认的预警段。',f'预警起于 {on}，比标注起点早 {lead:.4f} 天，覆盖 {int(b.n_windows)} 个窗口。','横轴负数表示回看。预警出现在验证结束后，关联不能证明根因。','先沿红线读参考时间，再顺箭头回溯预警，并解释原始信号仅是线索。',draw)
    a=t[t.label=='anomaly'].copy()
    leads=a.loc[a.anomaly_early_warning_30d,'lead_time_days'].dropna().sort_values()
    n=len(a);k=len(leads);med=leads.median()
    counts=[int(a[f'anomaly_early_warning_{j}d'].sum()) for j in [7,14,30]]
    assert k==counts[-1]
    def perf(z):
        f=start('07',z,f'30 天内，{n} 个异常事件中有 {k} 个得到预警' if z else f'ConvAE flagged {k} of {n} anomalies within 30 days',
        f'命中 {k} 个    /    未命中 {n-k} 个    /    命中事件的首次预警中位提前量为 {med:.2f} 天' if z else f'{k} detected    /    {n-k} missed    /    Median first lead among detected events only, {med:.2f} days',
        '按预警段起点匹配，三个回看期相互重叠。长回看期可能与验证期重叠，结果仅用于历史复核。' if z else 'Onset matching in nested horizons. Longer lookbacks can overlap validation. These are retrospective results.')
        label(f,.07,.674,'A    不同回看期的召回率' if z else 'A    Recall by lookback horizon')
        label(f,.55,.674,'B    首次预警提前量分布' if z else 'B    Distribution of first warning leads')
        ax=axis(f,.115,.20,.33,.41)
        ax.bar(range(3),np.array(counts)/n,color=[BLUE,BLUE,TEAL],width=.59)
        ax.set(ylim=(0,1),xticks=range(3),xticklabels=['7','14','30']);ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.set_ylabel('召回率' if z else 'Recall');ax.set_xlabel('回看期（天）' if z else 'Lookback (days)')
        for j,m in enumerate(counts):ax.text(j,m/n+.023,f'{m/n:.1%}\n{m}/{n}',ha='center',weight='bold')
        ax=axis(f,.594,.20,.333,.41)
        ax.hist(leads,bins=np.arange(0,31,5),rwidth=.88,color=TEAL)
        ax.axvline(med,color=ORANGE,ls='--',lw=2)
        ax.set_ylim(0,ax.get_ylim()[1]*1.24);ax.set_xlim(0,30)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True,nbins=5))
        ax.text(med+1,ax.get_ylim()[1]*.90,f'{med:.2f} '+('天' if z else 'days'),weight='bold',color=ORANGE)
        ax.set_ylabel('事件数' if z else 'Event count');ax.set_xlabel('首次提前量（天）' if z else 'First lead (days)')
        return f
    chart('07_warning_recall',a[['event_id','asset_id','lead_time_days','first_pre_interval_warning','interval_start','normal_validation_end']+[f'anomaly_early_warning_{j}d' for j in [7,14,30]]],[AET],
      '按异常事件统计预警段起点是否落入 7、14、30 天回看期，直方图只计有预警者。',f'各期命中 {counts}，30 天召回 {k/n:.1%}，中位提前量 {med:.2f} 天。','回看区间并非独立样本，长回看与校准期存在重叠风险。','先说明分母，再解释未命中事件没有提前量。',perf)
