"""固定 C 场文件序列，复用 M4 共同起点。每个训练文件只拟合一次，另测未见机组。"""
import csv,json,os,sys,copy
from pathlib import Path
from time import perf_counter as clock
from src.paths import PROJECT
from src import review_web
ROOT=PROJECT/".scada_cache"/"m8"
sys.path.insert(0,str(ROOT.parent/"ml8"))
import torch
from torch import nn
import numpy as np
import lightgbm as gb
import psutil
from src.scada.m5_data import project,PROJECTION
from src.scada.forecast import at,position,plan_for
from src.scada.virtual_sensor import fit,infer,masks
from src.scada.catalog import Catalog
from src.scada.readers import digest
from src.scada.similarity import retrieve

SEED=42
H=np.array([1,3,6])
FILES=["C-1","C-4","C-5","C-6","C-8","C-9"]
BASE=PROJECT/"reports/scada/20261230_202408_702642_m4"
CHANNELS=["power","wind","ambient","rotor","vibration"]
torch.set_num_threads(2)
torch.manual_seed(SEED)
np.random.seed(SEED)


def save(path,x):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(x,ensure_ascii=False,allow_nan=False),"utf8")
    os.replace(tmp,path)


def history(a,ix):
    # 最大索引等于 T。向后 144 格必须完整，缺口不跨越。
    if len(ix) and min(ix)<143:raise ValueError()
    return np.stack([a[t-143:t+1] for t in ix])


def features(x,n):
    a=x[:,:,:min(n,5)]
    if n<=5:return a[:,-1]
    return np.column_stack([a[:,[-1,-2,-4,-7,-13,-36,-72,-144]].reshape(len(x),-1),
        *[op(a[:,-k:]) for k in [6,18,36,144] for op in
          (lambda y:y.mean(1),lambda y:y.std(1),lambda y:(y[:,-1]-y[:,0])/(y.shape[1]-1))]])


class Network(nn.Module):
    def __init__(self,name):
        super().__init__()
        self.rnn=name=="LSTM"
        self.net=nn.LSTM(5,16,batch_first=True) if self.rnn else nn.Sequential(
          nn.Conv1d(5,16,3),nn.ReLU(),nn.Conv1d(16,16,3,dilation=2),nn.ReLU(),
          nn.Conv1d(16,16,3,dilation=4),nn.ReLU())
        self.head=nn.Linear(16,3)
    def forward(self,x):
        # 无右填充；最后一个卷积输出只依赖已观测序列。
        return self.head(self.net(x)[0][:,-1] if self.rnn else self.net(x.transpose(1,2))[:,:,-1])


def train_net(name,x,y,folder):
    torch.manual_seed(SEED)
    m=Network(name)
    opt=torch.optim.Adam(m.parameters(),lr=.006)
    x=torch.tensor(x[:,-36:],dtype=torch.float32)
    y=torch.tensor(y,dtype=torch.float32)
    cut=int(len(y)*.85)
    best=float("inf")
    for epoch in range(12):
        for u,v in zip(x[:cut].split(128),y[:cut].split(128)):
            loss=(m(u)-v).square().mean()
            opt.zero_grad();loss.backward();opt.step()
        with torch.no_grad():val=float((m(x[cut:])-y[cut:]).square().mean())
        if val<best:
            best,chosen,weights=val,epoch,copy.deepcopy(m.state_dict())
        elif epoch-chosen>=3:break
    torch.save(dict(state=weights,epoch=chosen+1),folder/(name+".pt"))
    m.load_state_dict(weights)
    m.eval()
    @torch.no_grad()
    def estimate(x):
        return m(torch.tensor(x[:,-36:],dtype=torch.float32)).numpy().astype(float)
    return estimate


def array(d):
    a=project(d)
    return np.column_stack([a[k] for k in CHANNELS]),a["target"]


def batch(a,left,right,stride):
    ids=np.arange(max(143,left),right-6,stride)
    x=history(a,ids)
    y=a[ids[:,None]+H,0]
    good=np.isfinite(x).all((1,2))&np.isfinite(y).all(1)
    return x[good],y[good],ids[good]


def measure(y,pred,ref,rad,total,ms,us):
    err=abs(y-pred)
    base=abs(y-ref).mean()
    return dict(n=len(y),total=total,coverage=len(y)/total,mae=float(err.mean()),
        rmse=float(np.mean(err**2)**.5),p95=float(np.quantile(err,.95)),
        gain=float(1-err.mean()/base) if base else None,
        interval=float((err<=rad).mean()) if rad is not None else None,width=float(2*rad) if rad is not None else None,
        train_ms=ms,us=us,rss_mb=psutil.Process().memory_info().rss/1048576)


def tree(x,y):
    cut=int(len(x)*.85)
    tr=gb.Dataset(x[:cut],label=y[:cut])
    val=gb.Dataset(x[cut:],label=y[cut:],reference=tr)
    return gb.train(dict(objective="regression",num_leaves=15,seed=SEED,num_threads=2,verbosity=-1),
                    tr,num_boost_round=65,valid_sets=[val],callbacks=[gb.early_stopping(6,verbose=False)])


def fit_set(d,folder):
    a,temp=array(d)
    t,e=[plan_for(d)[k] for k in ("train_stop","eval_start")]
    x,y,i=batch(a,0,t,12)
    z,b,j=batch(a,t,e,12)
    assert i[-1]+6<t<=j[0] and j[-1]+6<e
    # 遮掉训练/校准截止后的所有测点，独立重建最后一批历史特征。
    altered=a.copy();altered[e:]=np.nan
    np.testing.assert_equal(history(altered,j),z)
    mu=x.mean((0,1));sd=x.std((0,1));sd[sd==0]=1
    save(folder/"split.json",dict(train=t,cal=e,n=len(i),calibration=len(j),mean=mu.tolist(),sd=sd.tolist()))
    models={}
    for name,n in zip(["Power","Wind","Temperature","Multi","LightGBM"],[1,2,3,5,6]):
        start=clock()
        feats=features(x,n)
        group=[tree(feats,v) for v in y.T]
        ms=(clock()-start)*1000
        for idx,m in enumerate(group):m.save_model(str(folder/(name+str(idx)+".txt")))
        models[name]=(lambda u,g=group,k=n:np.column_stack([m.predict(features(u,k),num_threads=2) for m in g]),ms)
    for name in ("LSTM","TCN"):
        start=clock()
        fn=train_net(name,(x-mu)/sd,y,folder)
        models[name]=(lambda u,f=fn:f((u-mu)/sd),(clock()-start)*1000)
    # 经验区间只用独立校准标签。旧档案没有相应校准残差时保持空白。
    intervals={k:np.quantile(abs(fn(z)-b),.9,axis=0,method="higher") for k,(fn,_) in models.items()}
    train=np.isfinite(a[:t]).all(1)&np.isfinite(temp[:t])
    u,v=a[:t][train],temp[:t][train]
    aux={"Median":(lambda x:np.full(len(x),np.median(v)),0)}
    for name,n in (("Pair",2),("Ridge",5),("Nonlinear",5)):
        start=clock()
        if name=="Nonlinear":
            m=tree(u,v)
            fn=lambda x:m.predict(x,num_threads=2)
            m.save_model(str(folder/"temperature.txt"))
        else:
            params=fit(u[:,:n],v)
            save(folder/(name+".json"),params)
            fn=lambda x,p=params,n=n:infer(x[:,:n],p)
        aux[name]=(fn,(clock()-start)*1000)
    return models,intervals,aux,(a[t:e],temp[t:e])


def power(test,models,rad,group,src):
    a,_=array(test)
    plan=plan_for(test)
    uid=test["dataset_id"]
    base={}
    with (BASE/"points.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["dataset"]==uid:base.setdefault(position(plan,r["t"]),{})[int(r["horizon"])]=r
    ok=[i for i,points in base.items() if len(points)==3 and all(r["common"]=="True" for r in points.values())]
    x=history(a,ok)
    ix=np.array(ok)[np.isfinite(x).all((1,2))]
    assert (ix>=plan["eval_start"]).all() and (ix+6<len(a)).all()
    x=history(a,ix)
    y=a[ix[:,None]+H,0]
    assert np.isfinite(y).all()
    # 输入检查单独扰动每个查询的未来功率、风速和其他信号。
    for i in ix[::10]:
        alt=a.copy();alt[i+1:]+=999
        np.testing.assert_equal(features(history(alt,[i]),6),features(history(a,[i]),6))
    stats,series=[],[]
    for name in ["Persistence","Ridge","Similarity","DTW",*models]:
        if name in models:
            fn,ms=models[name]
            start=clock();pred=fn(x);us=(clock()-start)*1e6/len(ix)
        else:
            pred=np.array([[float(base[i][int(h*10)][name]) for h in H] for i in ix])
            ms=us=None
        for j,h in enumerate(H):
            if name=="Persistence":np.testing.assert_allclose(pred[:,j],x[:,-1,0])
            for i,value,target in zip(ix,pred[:,j],y[:,j]):
                assert abs(float(base[i][int(h*10)]["actual"])-target)<1e-9
                series.append([uid,group,name,int(h*10),at(plan,i),target,value])
            stats.append(dict(dataset=uid,source=src,split=group,method=name,horizon=str(h*10),kind="power",
              **measure(y[:,j],pred[:,j],x[:,-1,0],rad[name][j] if name in rad else None,len(base),ms,us)))
    return stats,series


def virtual(test,aux,cal,group,src):
    a,y=array(test)
    e=plan_for(test)["eval_start"]
    testset=(a[e:],y[e:])
    stats=[]
    for j,(label,step) in enumerate([("散点",1),("1h",6),("24h",144),("整通道",None)]):
        def estimate(pair,seed):
            x,y=pair
            i,_=masks(np.isfinite(x).all(1)&np.isfinite(y),step,seed)
            if step is None:i=i[np.isfinite(x).all(1)&np.isfinite(y)]
            p={}
            for k,(fn,ms) in aux.items():
                start=clock();v=fn(x[i]);p[k]=(v,ms,(clock()-start)*1e6/len(i))
            if step:
                start=clock();v=np.repeat(y[i[::step]-1],step)
                p["Hold"]=(v,0,(clock()-start)*1e6/len(i))
            return p,y[i],len(y) if step is None else len(i)
        p,b,_=estimate(cal,20261230+j)
        # 校准前半段选策略，后半段给区间，测试段不参与选择。
        cut=len(b)//2
        choice=min((k for k in ("Hold","Ridge","Nonlinear") if k in p),
                   key=lambda k:abs(p[k][0][:cut]-b[:cut]).mean())
        v,z,total=estimate(testset,20261330+j)
        v["Dynamic"]=v[choice]
        for name,(pred,ms,us) in v.items():
            errors=abs(p[choice if name=="Dynamic" else name][0]-b)[cut:]
            radius=float(np.quantile(errors,.9,method="higher")) if len(errors)>=30 else None
            stats.append(dict(dataset=test["dataset_id"],source=src,split=group,kind="temperature",
                horizon=label,method=name,choice=choice if name=="Dynamic" else "",
                **measure(z,pred,v["Median"][0],radius,total,ms,us)))
    return stats


def run(pilot=False):
    files=Catalog().scan().data_by_id
    signature=digest([PROJECTION,Path(__file__).read_text("utf8"),[files[k]["data_version"] for k in FILES]])
    root=ROOT/signature
    records=[];curves=[]
    for k in FILES[:1] if pilot else FILES:
        d=files[k]
        folder=root/k
        folder.mkdir(parents=True,exist_ok=True)
        checkpoint=folder/"done.json"
        if not checkpoint.exists():
            models,rad,aux,cal=fit_set(d,folder)
            stats,series=[],[]
            for group,uid in [("time",k)]+([("unseen","C-1")] if k=="C-4" else []):
                if group=="unseen":assert files[uid]["asset_id"]!=d["asset_id"]
                rows,data=power(files[uid],models,rad,group,k)
                stats.extend(rows+virtual(files[uid],aux,cal,group,k))
                series.extend(data)
            save(checkpoint,dict(rows=stats,curves=series))
        item=json.loads(checkpoint.read_text("utf8"))
        records.extend(item["rows"]);curves.extend(item["curves"])
        print(k,len(records),len(curves),flush=True)
    save(ROOT/("pilot.json" if pilot else "results.json"),dict(version=signature,seed=SEED,rows=records,curves=curves))


if __name__=="__main__":run("--pilot" in sys.argv)
