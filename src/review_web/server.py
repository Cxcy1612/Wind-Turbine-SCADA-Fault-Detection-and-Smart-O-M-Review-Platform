"""本机与隔离验收共用的 Uvicorn 生命周期。"""
import asyncio

import uvicorn


class ReviewServer(uvicorn.Server):
    async def shutdown(self, sockets=None):
        # Uvicorn 先等活动请求结束，最后才调用 ASGI lifespan 的清理逻辑。
        # 因此在等待之前结束长订阅并通知交互计算。批任务由原有检查点接管。
        runtime = self.config.app.state.runtime
        if runtime is not None:
            runtime.store.events.shutdown()
            await asyncio.to_thread(runtime.runs.stop_active)
        await super().shutdown(sockets=sockets)


def local_server(app, port=8765, log_level="info"):
    return ReviewServer(uvicorn.Config(
        app, host="127.0.0.1", port=port, proxy_headers=False, access_log=False,
        log_level=log_level, timeout_graceful_shutdown=8,
    ))
