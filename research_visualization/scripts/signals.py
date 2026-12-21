from .early import *

def signals():
    m=csv(SRC/'raw_census.csv').query("farm=='C'").set_index('event_id')
    r=m.loc[31];ref=pd.Timestamp(r.event_start);end=days(pd.Timestamp(r.event_end),ref)
    a=raw(31);df=a.loc[ref-pd.Timedelta(days=6):ref+pd.Timedelta(days=9)].copy()
    df['day']=days(df.index,ref);df['labelled_interval']=df.day.between(0,end)
    fields=['sensor_18_avg','sensor_144_avg','power_6_avg','sensor_140_avg','sensor_90_std']
    def draw(z):
        f=start('02',z,'异常标注区间内的五路 SCADA 信号' if z else 'Five SCADA channels across a labelled anomaly',
        f'事件 31   /   C 场机组 {r.asset_id}   /   10 分钟采样   /   浅橙色为原始异常标注区间' if z else f'Event 31    /    Farm C, turbine {r.asset_id}    /    10 min cadence    /    Shading indicates the labelled interval',
        '功率保留文件数值尺度，未换算为 kW。电压为高压侧二相电压，振动为机舱纵向振动标准差。' if z else 'Power retains the file scale. Voltage is phase 2 on the HV grid. Vibration is the standard deviation along the nacelle axis.')
        names=['冷却气温 (°C)','转子转速 (rpm)','有功功率（原尺度）','电压 (kV)','振动 SD (m/s²)'] if z else ['Cooling air (°C)','Rotor (rpm)','Power (file scale)','Voltage (kV)','Vibration SD (m/s²)']
        for i,k in enumerate(fields):
            y=.614-.109*i
            ax=axis(f,.227,y,.71,.094)
            ax.axvspan(0,end,color='#FCEBD8');ax.plot(df.day,df[k]/(1000 if i==3 else 1),c=[TEAL,BLUE][i%2],lw=.88)
            ax.set_xlim(-6,9);ax.set_xticks(np.arange(-6,10,2));ax.tick_params(labelbottom=i==4,labelsize=9.5)
            ax.yaxis.set_major_locator(MaxNLocator(2,prune='both'))
            text(f,.054,y+.047,names[i],10.7,DARK,'bold')
        ax.set_xlabel('距标注起点的时间（天）' if z else 'Time from labelled onset (days)')
        return f
    chart('02_signals',df.reset_index()[['time_stamp','day','labelled_interval']+fields],[original(31),RAW/'Wind Farm C/event_info.csv'],'发电机冷却空气温度、转子转速、功率、电压、振动的原始十分钟采样。','同一标注期内不同物理量的波动并不同步。','保留匿名数据尺度，不由波形判断根因。','从橙色区间对比各通道的变化。',draw)
    b=raw(36);mask=b.isna().all(axis=1)
    gap=b.index[mask];left=gap.min();right=gap.max()+pd.Timedelta(minutes=10)
    g=b.loc[left-pd.Timedelta(days=1):right+pd.Timedelta(days=1),['sensor_144_avg','power_6_avg']].copy()
    g['hour']=(g.index-left)/pd.Timedelta(hours=1);g['missing_timestamp']=g.index.isin(gap)
    width=(right-left)/pd.Timedelta(hours=1)
    assert len(gap)==width*6
    def gapdraw(z):
        f=start('02b',z,f'事件 36 缺少 {len(gap)} 个连续采样点' if z else f'Event 36 has {len(gap)} missing timestamps in a row',
          f'C   /   {left:%Y-%m-%d %H:%M}  –  {right:%Y-%m-%d %H:%M}     /     {width:g} '+('小时无记录' if z else 'hours without records'),
          '两侧曲线只连接实际采样点。空缺不能直接认定为停机，未进行插值。' if z else 'No interpolation. A gap in the data does not establish that the turbine stopped.')
        for j,k in enumerate(g.columns[:2]):
            ax=axis(f,.202,.464-.262*j,.73,.218)
            ax.axvspan(0,width,color='#F9E8D6');ax.plot(g.hour,g[k],color=[BLUE,TEAL][j])
            ax.set_xlim(-24,width+24);ax.set_xticks(np.arange(-24,width+25,12));ax.tick_params(labelbottom=bool(j))
            ax.text(.5,.5,'数据缺失' if z else 'Missing records',ha='center',transform=ax.transAxes,color=ORANGE,weight='bold')
            text(f,.055,.575-.262*j,(['转子转速\nrpm','有功功率\n文件尺度'] if z else ['Rotor speed\nrpm','Active power\nfile scale'])[j],11,DARK,'bold')
        ax.set_xlabel('相对首个缺失点的时间（小时）' if z else 'Time from first missing sample (hours)')
        return f
    chart('02b_gap',g.reset_index(),[original(36)],'按十分钟时间索引核查缺失点，空值断线。',f'缺口持续 {width:g} 小时，缺 {len(gap)} 条。','数据缺失原因未知。','说明如何保留缺口并避免停机误判。',gapdraw)
    data=a[fields+['sensor_8_avg','sensor_7_avg','sensor_139_std']].copy()
    data['cooling_minus_ambient']=a.sensor_18_avg-a.sensor_7_avg
    data['power_sd_60min']=a.power_6_avg.rolling(6,min_periods=6).std()
    cor=data.corr(method='spearman');ok=data.notna().astype(int);counts=ok.T.dot(ok)
    table=pd.DataFrame([dict(feature=u,other=v,rho=cor.loc[u,v],n=counts.loc[u,v]) for u in data for v in data])
    def corr(z):
        f=start('03',z,'转速、功率与工程特征之间的秩相关' if z else 'Rank correlations among SCADA and derived features',
        f'事件 31 全时段   /   {len(a):,} 个时间点   /   Spearman 相关系数，按变量对剔除缺失值' if z else f'Event 31, full history    /    {len(a):,} timestamps    /    Pairwise complete Spearman correlations',
        '温差为冷却空气温度减环境温度，功率波动取连续 6 点的样本标准差。相关关系不能推断因果。' if z else 'Temperature difference is cooling air minus ambient. Power variability is the sample SD over six consecutive readings.')
        names=['冷却气温','转子转速','有功功率','二相电压','机舱振动 SD','发电机转速','环境温度','一相电压 SD','冷却温差','功率波动'] if z else ['Cooling air','Rotor speed','Active power','Phase 2 voltage','Vibration SD','Generator speed','Ambient temp.','Phase 1 voltage SD','Cooling ΔT','Power SD']
        ax=axis(f,.27,.146,.595,.519,None)
        im=ax.imshow(cor,cmap=LinearSegmentedColormap.from_list('div',[ORANGE,'#FEFAF5',BLUE]),vmin=-1,vmax=1,aspect='auto')
        for i in range(10):
            for j in range(10):
                v=cor.iloc[i,j];ax.text(j,i,f'{v:.2f}',ha='center',va='center',color='white' if abs(v)>.66 else DARK,fontsize=9.8)
        ax.set_yticks(range(10),[f'{i+1:02}   {s}  ' for i,s in enumerate(names)])
        ax.set_xticks(range(10),[f'{i+1:02}' for i in range(10)]);ax.xaxis.tick_top()
        cb=f.colorbar(im,cax=f.add_axes([.885,.146,.013,.519]),ticks=[-1,-.5,0,.5,1]);cb.ax.set_title('ρ')
        return f
    chart('03_correlation',table,[original(31)],'八路信号和两个绘图时派生的工程特征，以 Spearman 秩相关和成对有效数表示。',f'转子转速与有功功率的秩相关为 {cor.iloc[1,2]:.3f}。','仅单事件全时段探索，派生量不代表既有模型输入。','用热图说明共线性与特征筛选思路。',corr)
