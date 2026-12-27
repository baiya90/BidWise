"""Worker 长任务执行入口（LangGraph 跑批 + A2A 服务端）。

与 api 分离，便于独立部署 / 扩缩容。W3 接入 LangGraph 执行循环后填充。
"""


def run() -> None:
    """worker 启动入口：`uv run bidwise-worker`。"""
    print("BidWise worker starting... (W3 接入 LangGraph 执行循环)")
