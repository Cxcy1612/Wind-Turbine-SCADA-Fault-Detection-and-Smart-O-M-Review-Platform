from .census import ROOT, BASE, RAW
import sys,os,json,shutil
from pathlib import Path
sys.path.insert(0,str(ROOT/'.viz_deps'))
import numpy as np, pandas as pd
import matplotlib as mpl
mpl.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.ticker import MaxNLocator,PercentFormatter
OUT=ROOT/'outputs'
AC=ROOT/'reports/agent_acceptance/20261220_205207_761349_offline_local'
OFF=OUT/'offline_detection/event_level_ml_vote_final'
AE=OUT/'predict_detection/all_turbines_autoencoders_improved'
FU=OUT/'explanation/three_source_explanation_fusion/integrated_logged_event_evidence.csv'
ST=OUT/'streaming_detection/farmC_general_multidetector_v5_evaluation/overall_streaming_metrics.json'
RAG=ROOT/'reports/phase35/20261219_214324_643877'
SRC=BASE/'source_data'
DARK='#102F4B'; BLUE='#215C8C'; TEAL='#008578'; ORANGE='#D06623'; RED='#AE3947'; SLATE='#50687B'; PALE='#ECF3F6'; GREY='#D4E0E6'
for sub in ('figures/ppt','figures/paper','source_data','reports','.cache'):
    (BASE/sub).mkdir(exist_ok=True,parents=True)
def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def rel(p):return str(p).replace('\\','/').replace(ROOT.as_posix()+'/','')
def text(f,x,y,s,size=11,c=DARK,weight='normal',align='left',**kw):
    return f.text(x,y,s,fontsize=size,color=c,weight=weight,ha=align,va='center',**kw)
def box(f,x,y,w,h,c):
    f.add_artist(Rectangle((x,y),w,h,transform=f.transFigure,fc=c,ec='none',zorder=-1))
def start(i,z,title,sub,foot):
    mpl.rcParams.update({'font.family':'Microsoft YaHei' if z else 'Arial','axes.unicode_minus':False,
       'font.size':11 if z else 10.5,'axes.edgecolor':GREY,'axes.spines.top':False,'axes.spines.right':False,
       'axes.spines.left':False,'xtick.color':SLATE,'ytick.color':SLATE,'xtick.major.size':0,'ytick.major.size':0,
       'axes.labelcolor':DARK,'text.color':DARK,'axes.axisbelow':True,'axes.labelpad':6,
       'legend.frameon':False,'pdf.fonttype':42,'svg.fonttype':'path','lines.linewidth':1.4})
    f=plt.figure(figsize=(12.8,7.2),facecolor='white',dpi=100)
    box(f,.055,.929,.029,.009,TEAL)
    text(f,.094,.934,'风电机组  /  历史数据分析' if z else 'WIND ENERGY     /     RETROSPECTIVE ANALYSIS',10,TEAL,'bold')
    text(f,.945,.934,('图  ' if z else 'FIGURE  ')+i.upper(),11,SLATE,'bold','right')
    text(f,.055,.854,title,22 if z else 21,DARK,'bold')
    text(f,.055,.781,sub,12 if z else 11,SLATE)
    box(f,.055,.087,.89,.0018,GREY)
    text(f,.055,.045,foot,10.3 if z else 10,SLATE)
    return f
def axis(f,x,y,w,h,grid='y'):
    a=f.add_axes([x,y,w,h])
    if grid:a.grid(axis=grid,color=GREY,lw=.6)
    return a
def label(f,x,y,s,c=TEAL):text(f,x,y,s,12,c,'bold')
def csv(p):return pd.read_csv(p,encoding='utf-8-sig')
REG=[]
def chart(key,df,files,note,conclusion,limit,pitch,draw):
    i=key.split('_')[0]
    if os.getenv('FIG_ONLY') and i not in os.environ['FIG_ONLY'].split(','):return
    stem='Figure_'+key
    print(stem,flush=True)
    df.to_csv(SRC/(stem+'.csv'),index=False,encoding='utf-8-sig')
    for z in (True,False):
        f=draw(z)
        path=BASE/'figures'/('ppt' if z else 'paper')
        if z:title=f.texts[2].get_text()
        # 检查画布边界与常见缺失显示，不用 bbox_inches=tight 改变交付分辨率。
        f.canvas.draw()
        renderer=f.canvas.get_renderer()
        for obj in f.findobj(mpl.text.Text):
            if not obj.get_visible() or not obj.get_text():continue
            if obj.get_text().strip().lower()=='nan':raise ValueError(stem+' invalid label')
            rect=obj.get_window_extent(renderer)
            if rect.width and rect.height and (rect.x0<-.5 or rect.y0<-.5 or rect.x1>f.bbox.width+.5 or rect.y1>f.bbox.height+.5):
                print('CHECK BOUNDS',stem,z,obj.get_text(),flush=True)
        for ext in (['png'] if z else ['png','pdf','svg']):
            name=path/(stem+'.'+ext)
            f.savefig(name,dpi=300,facecolor='white')
            if z and os.getenv('FIG_DESKTOP'):
                target=Path(os.environ['FIG_DESKTOP'])/'figures/ppt'
                target.mkdir(parents=True,exist_ok=True)
                shutil.copy2(name,target/name.name)
        plt.close(f)
    if i in ('02','02b','03','06','11'):
        files=[*files,RAW/'Wind Farm C/feature_description.csv']
    assert all(Path(p).exists() for p in files),files
    REG.append(dict(figure=stem,title=title,data=rel(SRC/(stem+'.csv')),sources=' | '.join(rel(p) for p in files),
        description=note,conclusion=conclusion,limitation=limit,pitch=pitch))
