"""临时后端 + 真实 Edge，业务 Cookie、SQLite 及确认动作均限定在临时环境。"""
import os, subprocess,sys
from pathlib import Path
from tempfile import TemporaryDirectory
from .m2_restart import backend
from .m3_batch import start

if __name__=="__main__":
    out=start("m69web")
    for name in sys.argv[1:] or ["m69"]:
        assert name in ("forecast","similarity","m5","m69")
        folder=out/name
        folder.mkdir()
        if name=="forecast":
            # 复用存档的独立对照，浏览器只向临时服务发起原有交互。
            from shutil import copyfile
            copyfile("reports/scada/20261230_202109_223042_m3/summary.json",folder/"summary.json")
        with TemporaryDirectory() as tmp,backend(Path(tmp)) as (c,_):
            url=f"http://127.0.0.1:{c.base_url.port}/"
            p=subprocess.run(["node","frontend/tests/"+name+".cjs",url,str(folder)],
                 env=dict(os.environ,ISOLATED_REVIEW_TEST=url),capture_output=True)
            data=p.stdout+p.stderr
            (folder/"browser.log").write_bytes(data)
            print(name,p.returncode,data.decode("utf8","replace")[-1100:],flush=True)
            if p.returncode:sys.exit(p.returncode)
