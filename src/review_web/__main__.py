"""仅监听本机，合成演示必须在进程启动时显式开启。"""
import argparse
import os

def main():
    parser = argparse.ArgumentParser(description="风机历史事件复核工作台")
    parser.add_argument("--example", action="store_true", help="只用合成示例，不访问真实归档")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    os.environ.update(DEEPSEEK_API_KEY="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    from .server import local_server
    from .app import create_app

    local_server(create_app(example=args.example), port=args.port).run()

if __name__ == "__main__":
    main()
