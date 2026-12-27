"""FastAPI 服务入口（SSE 网关 + 长任务管理）。

与 worker 分离，便于独立部署 / 水平扩展。
"""

from fastapi import FastAPI

app = FastAPI(title="BidWise Agent", version="0.1.0")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "bidwise-api"}


def run() -> None:
    """uvicorn 启动入口：`uv run bidwise-api`。"""
    import uvicorn

    uvicorn.run("bidwise_backend.api.main:app", host="0.0.0.0", port=8000)
