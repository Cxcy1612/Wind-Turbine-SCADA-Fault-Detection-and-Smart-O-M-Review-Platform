from .style import *

def overview():
    m=csv(SRC/'raw_census.csv')
    d=m.groupby('farm').agg(turbines=('asset_id','nunique'),events=('event_id','size'),rows=('rows','sum')).join(pd.crosstab(m.farm,m.event_label)).reset_index()
    d['core']=d.farm.eq('C')
    def draw(z):
        totals=f"{d.turbines.sum()} 台机组     /     {d.events.sum()} 个事件     /     {d.rows.sum():,} 条时序记录" if z else f"{d.turbines.sum()} turbines     /     {d.events.sum()} events     /     {d.rows.sum():,} time-series records"
        f=start('01',z,'三个风场的数据规模与事件构成' if z else 'SCADA coverage across three wind farms',totals,
          '事件标签按文件计数。C 场为核心实验集，记录数包含训练期与监测期。' if z else 'One label per event file. Farm C is the core study cohort. Counts include both training and monitoring records.')
        for x,s in zip([.059,.176,.31,.76],['风场','机组数','事件数与标签','时序记录数'] if z else ['Farm','Turbines','Events by label','SCADA rows']):label(f,x,.674,s,DARK)
        for x,s,c in [(.522,'正常' if z else 'Normal',BLUE),(.62,'异常' if z else 'Anomaly',ORANGE)]:
            box(f,x,.666,.013,.019,c);text(f,x+.019,.675,s,10)
        for j,r in d.iterrows():
            y=.55-j*.16
            box(f,.05,y-.066,.9,.131,'#EAF6F3' if r.core else '#F6F9FA')
            text(f,.061,y,r.farm,18,TEAL if r.core else DARK,'bold')
            if r.core:text(f,.096,y,'核心' if z else 'CORE',10,TEAL,'bold')
            text(f,.205,y,str(r.turbines),16,DARK,'bold','center')
            x=.31
            for v,c in [(r.normal,BLUE),(r.anomaly,ORANGE)]:
                w=.334*v/d.events.max()
                box(f,x,y-.033,w,.066,c)
                text(f,x+w/2,y,str(v),11,'white','bold','center');x+=w
            text(f,x+.012,y,str(r.events),13,DARK,'bold')
            text(f,.76,y,f'{r.rows:,}',15,DARK,'bold')
            box(f,.76,y-.046,.157*r.rows/d.rows.max(),.007,TEAL)
        return f
    chart('01_dataset',d,[SRC/'raw_census.csv',*sorted(RAW.glob('Wind Farm ?/event_info.csv')),*[ROOT/v for v in m.file]],
      '逐个事件文件统计唯一机组、标签和原始数据行，跨场机组按风场分别计数。',f'C 场含 {int(d.iloc[-1].events)} 个事件，约占全部记录的 {d.iloc[-1].rows/d.rows.sum():.1%}。','行数不是独立事件数，匿名时间不可直接跨场对齐。','先介绍三个风场，再指向绿色高亮的核心实验集。',draw)
