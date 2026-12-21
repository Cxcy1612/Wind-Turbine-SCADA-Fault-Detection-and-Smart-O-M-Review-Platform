"""从项目根目录运行 python demo_evidence.py --event-id 58。"""
import argparse
import json

from src.tools import get_event_evidence


def main() -> int:
    parser = argparse.ArgumentParser(description="查询本地风电事件证据，输出 JSON")
    parser.add_argument("--event-id", required=True, help="实验事件编号")
    args = parser.parse_args()
    data = get_event_evidence(args.event_id)
    print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
    return int("error" in data)


if __name__ == "__main__":
    raise SystemExit(main())
