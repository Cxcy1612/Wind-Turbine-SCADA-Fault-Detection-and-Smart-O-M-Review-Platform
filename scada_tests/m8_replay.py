"""只读 M8 检查点，复算功率预测、动态选择和校准区间。没有训练路径。"""
from . import m8 as m
from .m3_batch import start
import json,csv,math
import numpy as np


def read(p):
    return json.loads(p.read_text("utf8"))


def run(out):
    data=read(m.ROOT/"results.json")
    version=data["version"]
    cat=m.Catalog().scan().data_by_id
    assert version==m.digest([m.PROJECTION,m.Path(m.__file__).read_text("utf8"),[cat[k]["data_version"] for k in m.FILES]])
    def same(a,b):
        np.testing.assert_allclose(a,b,rtol=1e-5,atol=1e-7)
    models={}
    checks=[]
    for uid in m.FILES:
        root=m.ROOT/version/uid
        d=cat[uid]
        a,y=m.array(d)
        split=read(root/"split.json")
        t,e=split["train"],split["cal"]
        assert t==m.plan_for(d)["train_stop"] and e==m.plan_for(d)["eval_start"]
        tr,_,i=m.batch(a,0,t,12)
        z,b,j=m.batch(a,t,e,12)
        assert max(i)+6<t<=min(j) and max(j)+6<e
        same(tr.mean((0,1)),split["mean"])
        good=np.isfinite(a[:t]).all(1)&np.isfinite(y[:t])
        med=np.median(y[:t][good])
        aux={"Median":(lambda x:np.full(len(x),med),0)}
        for name,n in [("Pair",2),("Ridge",5)]:
            p=read(root/(name+".json"))
            aux[name]=(lambda x,p=p,n=n:m.infer(x[:,:n],p),0)
        temp=m.gb.Booster(model_file=str(root/"temperature.txt"))
        aux["Nonlinear"]=(lambda x:temp.predict(x,num_threads=2),0)
        for n,name in zip([1,2,3,5,6],["Power","Wind","Temperature","Multi","LightGBM"]):
            trees=[m.gb.Booster(model_file=str(root/(name+str(i)+".txt"))) for i in range(3)]
            models[name]=(lambda x,trees=trees,n=n:np.column_stack([tree.predict(m.features(x,n),num_threads=2) for tree in trees]),0)
        for name in ("LSTM","TCN"):
            net=m.Network(name)
            net.load_state_dict(m.torch.load(root/(name+".pt"),map_location="cpu",weights_only=True)["state"])
            net.eval()
            def infer(x,net=net):
                with m.torch.no_grad():
                    return net(m.torch.tensor(((x-split["mean"])/split["sd"])[:,-36:],dtype=m.torch.float32)).numpy().astype(float)
            models[name]=(infer,0)
        radii={n:np.quantile(abs(fn(z)-b),.9,axis=0,method="higher") for n,(fn,_) in models.items()}
        for group,k in [("time",uid)]+([("unseen","C-1")] if uid=="C-4" else []):
            if group=="unseen":assert cat[k]["asset_id"]!=d["asset_id"]
            rows,series=m.power(cat[k],models,radii,group,uid)
            new=m.virtual(cat[k],aux,(a[t:e],y[t:e]),group,uid)
            idx={(r["kind"],r["method"],r["horizon"]):r for r in data["rows"] if r["dataset"]==k and r["split"]==group}
            for row in rows+new:
                old=idx[row["kind"],row["method"],row["horizon"]]
                for key in ("n","mae","rmse","p95","gain","interval","width"):
                    if old[key] is not None:same(old[key],row[key])
                assert row.get("choice")==old.get("choice")
            saved=[r for r in data["curves"] if r[0]==k and r[1]==group]
            assert [r[:5] for r in saved]==[r[:5] for r in series]
            same([r[5:] for r in saved],[r[5:] for r in series])
            checks.append(dict(source=uid,test=k,train_asset=d["asset_id"],asset=cat[k]["asset_id"],
                       split=group,points=len(saved),metrics=len(idx),train_stop=t,eval_start=e,common=rows[0]["n"],candidates=rows[0]["total"]))
    assert sum(x["points"] for x in checks)==len(data["curves"])
    assert sum(x["metrics"] for x in checks)==len(data["rows"])
    m.save(out/"verified.json",dict(seed=data["seed"],version=version,checks=checks))
    with (out/"metrics.csv").open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,list(data["rows"][0])+["choice"])
        w.writeheader()
        w.writerows(data["rows"])
    with (out/"points.csv").open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["dataset","split","method","minutes","T","actual","prediction"])
        w.writerows(data["curves"])
    print("verified",checks)


if __name__=="__main__":run(start("m8verify"))
