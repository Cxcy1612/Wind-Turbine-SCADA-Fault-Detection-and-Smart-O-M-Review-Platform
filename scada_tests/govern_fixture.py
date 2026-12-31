"""只在临时后端注入暂停点，解锁后原样执行真实本地算法。"""
import os
import time


def gated(directory,*args):
    from src.scada.supplement import inspect_window
    if (directory/"hold").exists():
        (directory/"reader").write_text(str(os.getpid()))
        until=time.monotonic()+25
        while (directory/"hold").exists() and time.monotonic()<until:
            time.sleep(.025)
    return inspect_window(*args)
