"""历史复核工作流。项目内的可选依赖只在导入 Agent 包时启用。"""
import sys

from ..paths import PROJECT

_deps = str(PROJECT / ".agent_deps")
if (PROJECT / ".agent_deps").is_dir() and _deps not in sys.path:
    sys.path.insert(0, _deps)
