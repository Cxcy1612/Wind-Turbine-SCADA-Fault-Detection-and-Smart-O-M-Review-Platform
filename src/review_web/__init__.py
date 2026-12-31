"""历史事件复核工作台。只在本包入口加载独立的 Web 依赖。"""
import sys
from ..paths import PROJECT

_web_deps = PROJECT / ".web_deps"
if _web_deps.is_dir():
    sys.path.insert(0, str(_web_deps))
