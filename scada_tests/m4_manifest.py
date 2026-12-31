"""补全 WIND_SCADA_ACCEPTANCE 的逐案字段，版本取实际工作树内容，包含未提交源码。"""
from hashlib import sha256
from pathlib import Path
import csv
import json
from .m3_batch import PROJECT,save
from .m4_experiment import ARCHIVE


def manifest(out):
    def read(name):
        return json.loads((out/name).read_text("utf8"))
    def sha(p):
        return sha256(p.read_bytes()).hexdigest()
    paths=[p for folder in ("src/scada","src/review_web","frontend/src/scada","scada_tests")
           for p in (PROJECT/folder).iterdir() if p.suffix in (".vue",".ts",".css",".py")]
    paths += [PROJECT/name for name in ["src/retrieval/evidence_gate.py","src/retrieval/bm25.py",
              "src/agent/governance.py","frontend/src/scada.ts","frontend/tests/similarity.cjs","run_review_web.ps1"]]
    code={p.relative_to(PROJECT).as_posix():sha(p) for p in paths}
    source=json.loads((ARCHIVE/"splits.json").read_text("utf8"))
    versions={key:item["data_version"] for key,item in source["files"].items()}
    version=lambda obj:sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()
    save(out,"versions.json",dict(code=code,data=versions,code_version=version(code),data_version=version(versions)))
    obs=read("observations.json")
    leaks=read("violations.json")
    ui=read("browser.json")
    with (out/"eligibility.csv").open(encoding="utf-8-sig") as f:
        rows=list(csv.DictReader(f))
    assert all(r["raw_version"]==source["files"][r["dataset"]]["raw_version"] for r in rows)
    extra={k:sum(int(r[k]) for r in rows) for k in ["checked","self_count","overlap","future","gap"]}
    data={"M4-01":dict(per_mode=obs["isolation"],checked=leaks,additional=extra,real_gap=obs["gap"]),
          "M4-02":dict(before=obs["initial_hash"],outcomes=obs["follow"],future=obs["future"]),
          "M4-03":dict(**obs["empty"],agent=obs["http"]["empty"]),
          "M4-API":dict(http=obs["http"],restore=obs["recovery"]),
          "M4-UI":{k:{s:v[s] for s in ("width","height","sse","issues")} for k,v in ui.items()},
          "M4-EXP":dict(files=leaks["files"],origins=leaks["origins"],m3_rows=leaks["m3_rows"])}
    cases=[]
    for item in read("acceptance.json")["cases"]:
        key=item["id"]
        path={"M4-UI":"frontend/tests/similarity.cjs","M4-EXP":"scada_tests/m4_experiment.py"}.get(
            key,"scada_tests/test_similarity.py")
        for name in item["evidence"]:
            assert (out/name).is_file()
        cases.append(dict(id=key,status=item["status"],test_or_steps=[path,*item["tests"]],observed=data[key],
                          evidence_path=item["evidence"],reason=None,data_version=version(versions),code_version=version(code)))
    save(out,"cases.json",cases)


if __name__=="__main__":
    import sys
    manifest(Path(sys.argv[1]))
