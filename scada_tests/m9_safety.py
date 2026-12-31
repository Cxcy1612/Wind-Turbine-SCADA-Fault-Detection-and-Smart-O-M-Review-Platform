"""故障与授权对照，单列测试耗时，不混入正常查询时延。每一轮使用新的业务库。"""
import unittest,time
from .test_review_ops import Business,GraphTests
from .m3_batch import start,save


def run():
    out=start("safety")
    rows=[]
    for provider in ["rule","mock"]:
        for arch in ["single","skills","multi"]:
            suite=unittest.TestSuite()
            for base in (GraphTests,Business):
                cls=type(base.__name__+"_"+provider+"_"+arch,(base,),dict(architecture=arch,provider=provider))
                suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(cls))
            begin=time.perf_counter()
            with (out/(provider+"-"+arch+".log")).open("x",encoding="utf8") as f:
                r=unittest.TextTestRunner(stream=f,verbosity=2).run(suite)
            rows.append(dict(provider=provider,architecture=arch,count=r.testsRun,errors=len(r.errors),
                             failures=len(r.failures),skipped=len(r.skipped),elapsed=time.perf_counter()-begin))
            print(rows[-1],flush=True)
    save(out,"matrix.json",rows)
    assert all(row["count"]==7 and not row["errors"]+row["failures"]+row["skipped"] for row in rows)


if __name__=="__main__":run()
