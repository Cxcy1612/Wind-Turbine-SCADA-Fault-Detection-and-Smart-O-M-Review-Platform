"""只读取 CARE 原始文件头和前四列。文件大小及 mtime 未变时复用逐文件计数。"""
import csv
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
BASE=ROOT/'research_visualization'
RAW=ROOT/'data/raw/CARE_To_Compare'
OUT=BASE/'source_data/raw_census.csv'

def census(refresh=False):
    OUT.parent.mkdir(exist_ok=True,parents=True)
    cached={}
    if not refresh and OUT.exists():
        with OUT.open(encoding="utf-8-sig") as f:
            cached={r["file"]:r for r in csv.DictReader(f)}
    rows=[]
    for farm in sorted(RAW.glob("Wind Farm ?")):
        with (farm/'event_info.csv').open(encoding='utf-8-sig') as f:
            meta={int(r["event_id"]):r for r in csv.DictReader(f,delimiter=";")}
        fs=sorted((farm/'datasets').glob('*.csv'),key=lambda p:int(p.stem))
        assert set(meta)=={int(p.stem) for p in fs}
        for p in fs:
            name=p.relative_to(ROOT).as_posix()
            stat=p.stat()
            old=cached.get(name,{})
            if (str(stat.st_size),str(stat.st_mtime_ns))==(old.get('bytes'),old.get('mtime_ns')):
                r=old
            else:
                counts=Counter()
                with p.open('rb',buffering=4*1024*1024) as f:
                    header=f.readline().decode("utf-8-sig").strip().split(';')
                    assert header[:4]==['time_stamp','asset_id','id','train_test']
                    for row in f:
                        if len(row)<5:continue
                        _,asset,_,part,_=row.split(b";",4)
                        counts[asset,part]+=1
                assets={a for a,b in counts}
                assert len(assets)==1 and all(b in (b'train',b'test',b'prediction') for _,b in counts),counts
                r=dict(file=name,farm=farm.name[-1],event_id=p.stem,asset_id=assets.pop().decode(),
                       rows=sum(counts.values()),training_rows=sum(n for (a,b),n in counts.items() if b==b'train'),
                       columns=len(header),bytes=stat.st_size,mtime_ns=stat.st_mtime_ns)
            r.update({k:meta[int(p.stem)][k] for k in ('event_label','event_start','event_end')})
            rows.append(r)
        print(farm.name,len(fs),sum(int(r['rows']) for r in rows if r["farm"]==farm.name[-1]),flush=True)
    with OUT.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

if __name__=="__main__":
    census()
