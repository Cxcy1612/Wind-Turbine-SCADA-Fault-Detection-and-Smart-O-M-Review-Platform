from .early import *
import re
result=AC/'result.json';pair=AC/'paired.json';dev=AC/'DEVELOPMENT.md'
def fusion():
    f0=csv(FU).sort_values('event_id')
    d=f0[['event_id','v2_final_status','v5_meaningful_detected','cae_pre_window_warning_detected','three_source_relationship','integrated_final_status']].copy()
    d['conflict']=d.three_source_relationship.str.contains('conflict')
    r=read(result);stats=r['stats'];paired=read(pair)['events']
    assert len(d)==len(paired)==stats['events']
    for row in paired:
        b=d.loc[d.event_id==int(row['event_id'])].iloc[0]
        assert (b.integrated_final_status,b.conflict,b.cae_pre_window_warning_detected)==(row['status'],row['conflict'],row['warning'])
    assert stats['status']==d.integrated_final_status.value_counts().to_dict()
    n=len(d);nc=d.conflict.sum();nw=d.cae_pre_window_warning_detected.sum()
    assert nc==stats['conflicts'] and nw==stats['warnings']
    def heat(z):
        fig=start('08a',z,'58 个历史事件的多模型证据矩阵' if z else 'Evidence and fusion decisions for 58 historical events',
          '逐行读取事件编号   /   流式检测按有效告警判定   /   ConvAE 按窗口前预警判定' if z else 'Event IDs at left    /    Streaming uses meaningful overlap    /    ConvAE uses pre-window warning episodes',
          '流式与预警列的灰色代表未检出，冲突列的空白代表没有冲突标记。Fusion 为原始归档状态。' if z else 'Gray means no detection in the two alert columns. White means no conflict flag. Fusion reproduces the archived status.')
        colors=[TEAL,ORANGE,BLUE,'#9062AA','#D8E2EA',RED,'#333C42','white']
        for j,nm in enumerate(['正常','异常','需复核','有告警 / 预警','未检出','冲突','缺失'] if z else ['Normal','Anomaly','Review','Alert / warning','No alert','Conflict','Missing']):
            x=.06+np.array([0,.107,.224,.340,.5,.635,.744])[j]
            box(fig,x,.698,.013,.018,colors[j]);text(fig,x+.018,.707,nm,10)
        for x,q in zip([.096,.562],np.array_split(d.to_numpy(),2)):
            ax=axis(fig,x,.114,.371,.514,None)
            vals=[]
            for eid,v2,v5,cae,_,final,cf in q:
                def cat(x):return {'normal':0,'anomaly':1,'review_required':2}.get(x,6)
                def yes(x):return 6 if pd.isna(x) else 3 if x else 4
                vals.append([cat(v2),yes(v5),yes(cae),5 if cf else 7,cat(final)])
            ax.pcolormesh(vals,cmap=mpl.colors.ListedColormap(colors),vmin=0,vmax=7,edgecolors='white',linewidth=.55)
            ax.invert_yaxis();ax.set_xticks(np.arange(5)+.5,['离线','流式','ConvAE','冲突','融合'] if z else ['Offline','Stream','ConvAE','Conflict','Fusion']);ax.xaxis.tick_top()
            ax.set_yticks(np.arange(len(q))+.5,q[:,0],fontsize=6.65);ax.tick_params(axis='x',labelsize=10)
            for l in ax.get_yticklabels():
                if l.get_text() in ('58','36'):l.set_color(RED);l.set_weight('bold')
        return fig
    chart('08a_evidence',d,[FU,pair,result],'按事件编号对齐离线、流式、提前预警、冲突和融合状态，并与 paired.json 逐条核对。',f'{nc} 个冲突案例中，{sum(d.conflict & d.integrated_final_status.eq("review_required"))} 个要求复核。','不同模型的观察期和检出定义不同，未检出不等于健康。','从事件 58 一行说明为何保留分歧。',heat)
    names=['review_required','anomaly','normal','conflict','warning'];counts=[stats['status'][k] for k in names[:3]]+[nc,nw]
    def bars(z):
        fig=start('08b',z,f'融合结果中有 {counts[0]} 个事件需要人工复核' if z else f'Fusion refers {counts[0]} events for human review',
         'C 场   /   同一批 58 个事件   /   最终状态互斥，证据标记可重叠' if z else 'Farm C    /    58 events    /    Exclusive final decisions and overlapping evidence flags',
         '下方两个标记可与上方任一状态同时出现，不能把五项相加。' if z else 'Each flag may co-occur with a final decision. Only the three upper rows sum to the cohort size.')
        label(fig,.055,.684,'A    最终状态' if z else 'A    Final status')
        label(fig,.055,.371,'B    证据标记' if z else 'B    Evidence flags')
        for i,(k,c) in enumerate(zip(['需要人工复核','异常','正常','模型冲突','提前预警'] if z else ['Review required','Anomaly','Normal','Model conflict','Early warning'],counts)):
            y=.608-.084*i-(.06 if i>=3 else 0)
            text(fig,.067,y,k,12,DARK,'bold');box(fig,.273,y-.021,.494,.042,PALE)
            box(fig,.273,y-.021,.494*c/n,.042,[BLUE,ORANGE,TEAL,RED,'#9062AA'][i])
            text(fig,.795,y,f'{c}   /   {n}',12,DARK,'bold');text(fig,.94,y,f'{c/n:.1%}',12,SLATE,'normal','right')
        return fig
    chart('08b_fusion',pd.DataFrame(dict(category=names,count=counts,total=n)),[FU,pair,result],'分别统计最终状态和两个重叠标记。',f'需复核、异常、正常分别为 {counts[:3]}，冲突 {nc}，提前预警 {nw}。','模型决策不是故障真值。','不要把冲突和预警当作额外事件数。',bars)
    e=f0[f0.event_id==58].iloc[0];ev=next(v for v in paired if v['event_id']=='58')
    st=ev['structured'];cites=st['cited_knowledge'];pr=st['provenance']
    log=AE/'event_58_normal/warning_episodes.csv';episode=csv(log).iloc[0]
    key=episode.dominant_top_sensor
    on=pd.Timestamp(e.cae_earliest_warning_time);off=pd.Timestamp(e.cae_latest_warning_time)
    t=raw(58).loc[on-pd.Timedelta('1D'):on+pd.Timedelta('1D'),[key]].copy()
    t['hour']=(t.index-on)/pd.Timedelta(hours=1)
    for col in ['event_id','metadata_start','cae_asset_id','v2_final_status','v2_mean_probability','v5_related_episode_count','cae_earliest_lead_time_days','cae_total_pre_window_warning_hours','cae_earliest_warning_time','cae_latest_warning_time','three_source_relationship','integrated_final_status']:t[col]=e[col]
    t['knowledge']=' | '.join(cites.values());t['selection']=','.join(pr['selected_event_evidence'])
    assert ev['conflict'] and e.integrated_final_status=='review_required' and e.v2_final_status=='normal' and st['generation']=='mock' and key=='sensor_140_std'
    def case(z):
        fig=start('11',z,'事件 58 为什么需要人工复核？' if z else 'Why did Event 58 require human review?',
          f'C 场   /   机组 {e.cae_asset_id}   /   窗口起点 {e.metadata_start[:16]}   /   Mock Agent 历史复核' if z else f'Farm C    /    Turbine {e.cae_asset_id}    /    Window start {e.metadata_start[:16]}    /    Offline Mock Agent',
          'Fusion 保留原判断。预警段按首末时间计算，重构误差提示异常线索，不能单独确认设备故障。' if z else 'Fusion is preserved. Duration is the span between endpoints. A reconstruction error alone cannot establish a fault.')
        label(fig,.055,.674,'01    SCADA   /   二相电压标准差' if z else '01    SCADA   /   Phase 2 voltage SD')
        ax=axis(fig,.113,.435,.337,.182)
        ax.axvspan(0,(off-on)/pd.Timedelta('1h'),color='#FCE3CE')
        ax.plot(t.hour,t[key],color=BLUE,lw=1.2)
        ax.set(xlim=(-24,24),xticks=[-24,-12,0,12,24])
        ax.set_ylabel('V',rotation=0,labelpad=10,va='center')
        ax.text(.54,.88,'预警段' if z else 'Episode',ha='center',fontsize=9,color=ORANGE,transform=ax.transAxes)
        ax.set_xlabel('距首次预警（小时）' if z else 'Hours from warning onset')
        label(fig,.505,.674,'02    三条检测证据' if z else '02    Detection evidence')
        for j,(a,b) in enumerate(zip(['离线','流式','ConvAE'] if z else ['Offline','Stream','ConvAE'],
             [f'正常，平均异常概率 {e.v2_mean_probability:.2%}',f'{e.v5_related_episode_count} 个相关告警',f'提前 {e.cae_earliest_lead_time_days:.4f} 天，跨度 {e.cae_total_pre_window_warning_hours:g} 小时'] if z else [f'Normal, mean score {e.v2_mean_probability:.2%}',f'{e.v5_related_episode_count} related alerts',f'{e.cae_earliest_lead_time_days:.4f} days early, {e.cae_total_pre_window_warning_hours:g} h span'])):
            y=.588-j*.093
            box(fig,.51,y-.033,.004,.066,[BLUE,TEAL,ORANGE][j]);text(fig,.53,y,a,11.7,DARK,'bold');text(fig,.632,y,b,11.4)
        for x,w,head,line1,line2,c in [
            (.055,.273,'03   Fusion','模型证据冲突' if z else 'Conflicting time scales','需人工复核' if z else 'Review required',ORANGE),
            (.34,.286,'04   RAG   /   '+pr['protocol'],*list(cites.values()),TEAL),
            (.638,.307,'05   Agent   /   Mock','对照不同检测窗口' if z else 'Check detection windows','  '.join(pr['selected_event_evidence']),BLUE)]:
            box(fig,x,.137,w,.168,PALE);text(fig,x+.016,.267,head,11,c,'bold');text(fig,x+.016,.217,line1,11.5,DARK,'bold');text(fig,x+.016,.17,line2,10.5,SLATE)
        return fig
    chart('11_agent_case',t.reset_index(),[FU,original(58),log,pair],'原始二相电压标准差、三条归档证据与同一事件 structured 选择记录。',f'离线平均概率 {e.v2_mean_probability:.2%}，相关告警 {e.v5_related_episode_count} 个，提前 {e.cae_earliest_lead_time_days:.4f} 天，Fusion 要求复核。','原始标签为正常。Fusion 记首末跨度 6 小时，预警文件按 7 个小时窗口计数。Mock 不是在线诊断。','按时间尺度解释冲突，再指出 Agent 选取的知识与证据编号。',case)
