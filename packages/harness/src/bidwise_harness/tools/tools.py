"""ToolRegistry：统一注册工具，给每次调用加超时、重试、幂等。

W2 组件之一。职责边界（重要）：
    - 只管「统一调用 + 超时 + 重试 + 幂等」；
    - 不管鉴权（那是 PermissionManager 的事）；
    - 不管执行隔离（dangerous 工具的执行后端 Sandbox 后续接入）。
"""

# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

# logging：Python 标准日志库。用它代替 print 的原因：
#   1. 能分级（DEBUG/INFO/WARNING/ERROR），可按需控制输出；
#   2. 格式、输出目标（文件/控制台）都可统一配置；
#   3. 面试讲「哪些操作被重试 / 拦截」时，日志就是可展示的证据。
import logging

# ThreadPoolExecutor：线程池，能把函数丢到「独立线程」里执行。
# 我们用它在另一个线程跑工具，主线程在限定时间内等结果，实现「超时」。
from concurrent.futures import ThreadPoolExecutor

# 类型注解用：
#   - Any：任意类型（工具返回什么我们不确定，用 Any 兜底）；
#   - Callable：可调用对象（函数、lambda、实现了 __call__ 的对象都算）。
# Callable[..., Any] 表示「参数不限、返回 Any」的可调用对象。
from typing import Any, Callable

# 获取当前模块的 logger。惯例用 __name__，这样日志能显示来源模块名。
logger = logging.getLogger(__name__)


class ToolRegistry:
    """统一管理工具的注册与调用。

    三个核心能力：
        1. 超时 —— 单次调用超过 timeout 秒算失败；
        2. 重试 —— 失败/超时后最多重试 max_retries 次；
        3. 幂等 —— 同一 call_id 且上次成功，直接返回缓存，不重复执行。
    """

    def __init__(self) -> None:
        # 注册表：工具名 -> 元信息（func / risk_level / timeout / max_retries）。
        # dict[str, dict[str, Any]] 表示「字符串 -> 字典」的两层结构。
        self._registry: dict[str, dict[str, Any]] = {}
        # 幂等缓存：call_id -> 成功结果。注意：只缓存成功结果，失败不缓存。
        self._idempotency_cache: dict[str, str] = {}

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def register(
        self,
        name: str,
        func: Callable[..., Any],
        *,
        risk_level: str = "safe",
        timeout: int = 10,
        max_retries: int = 3,
    ) -> None:
        """注册一个工具及其元信息。

        参数里那个单独的 `*`：它之后的参数（risk_level/timeout/max_retries）
        只能用「关键字」方式传，不能用位置参数，例如：
            register("add", add, "safe", 10, 3)          # ❌ 会报错
            register("add", add, risk_level="safe")      # ✅ 正确
        这样能避免「参数顺序记错导致传错值」的坑，可读性也更好。

        参数：
            name        —— 工具名（唯一）
            func        —— 实际执行的可调用对象，调用时传 **args
            risk_level  —— safe / sensitive / dangerous（供 PermissionManager / Sandbox 用）
            timeout     —— 单次调用超时秒数
            max_retries —— 失败/超时后的最大重试次数
        """
        # 前置校验：早失败、早发现。注册时就拦下非法输入，
        # 避免把错误拖到真正调用时才暴露。
        if not callable(func):
            raise TypeError(f"工具 {name!r} 的 func 必须是可调用对象")
        if risk_level not in ("safe", "sensitive", "dangerous"):
            raise ValueError(f"risk_level 只能是 safe/sensitive/dangerous，收到 {risk_level!r}")

        self._registry[name] = {
            "func": func,
            "risk_level": risk_level,
            "timeout": timeout,
            "max_retries": max_retries,
        }
        # logging 用 %s 占位符而非 f-string：这样「日志级别被关闭」时不会先拼字符串，更省。
        logger.info("注册工具：%s（risk=%s, timeout=%ss, retries=%s）", name, risk_level, timeout, max_retries)

    # ------------------------------------------------------------------
    # 调用
    # ------------------------------------------------------------------
    def invoke(self, name: str, args: dict, call_id: str = None) -> str:
        """统一调用入口（不含鉴权）。

        流程：
            1. call_id 命中幂等缓存 → 直接返回（幂等）；
            2. 尝试调用，失败/超时则重试（最多 max_retries 次）；
            3. 成功后写入幂等缓存。

        注意：用「重试循环」而非递归，逻辑更直观、也不怕栈溢出。
        """
        tool = self._registry.get(name)
        if tool is None:
            raise KeyError(f"未注册的工具：{name!r}")

        # —— 幂等：同一 call_id 且上次成功，直接返回缓存 ——
        # 幂等的意义：网络抖动可能导致「同一次调用」被重复提交。
        # 如果工具有副作用（如重复扣款），重复执行就出事故了。
        # 所以同一 call_id 只真正执行一次，后续直接复用第一次的成功结果。
        if call_id is not None and call_id in self._idempotency_cache:
            logger.info("幂等命中：%s（call_id=%s）", name, call_id)
            return self._idempotency_cache[call_id]

        func: Callable[..., Any] = tool["func"]
        timeout: int = tool["timeout"]
        max_retries: int = tool["max_retries"]

        last_error: Exception | None = None
        # 尝试次数 = 1 次初始 + max_retries 次重试。
        # range(1, max_retries + 2)：例如 max_retries=3 时是 1,2,3,4，共 4 次。
        for attempt in range(1, max_retries + 2):
            try:
                result = self._call_with_timeout(func, args, timeout)
            except Exception as exc:  # 工具异常类型不可预知，统一兜住后走重试
                last_error = exc
                logger.warning("工具 %s 第 %d 次调用失败：%s", name, attempt, exc)
                continue  # 失败则进入下一次循环（即重试）

            # 成功：统一转成字符串（方便存上下文 / 给模型看），写入幂等缓存，返回
            result_str = str(result)
            if call_id is not None:
                self._idempotency_cache[call_id] = result_str
            return result_str

        # 循环正常结束（没被 return 打断）说明全部尝试都失败
        raise RuntimeError(f"工具 {name!r} 重试 {max_retries} 次后仍失败：{last_error}")

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_risk_level(self, name: str) -> str:
        """查工具风险等级（供 PermissionManager / Sandbox 用）。"""
        tool = self._registry.get(name)
        if tool is None:
            raise KeyError(f"未注册的工具：{name!r}")
        return tool["risk_level"]

    def list_tools(self) -> list[str]:
        """列出所有工具名（给模型看 schema 用）。"""
        return list(self._registry.keys())

    # ------------------------------------------------------------------
    # 内部：带超时的调用
    # ------------------------------------------------------------------
    @staticmethod
    def _call_with_timeout(func: Callable[..., Any], args: dict, timeout: int) -> Any:
        """在独立线程里执行 func，超时则立即抛 TimeoutError 并返回。

        为什么「超时」要靠线程池实现：
            Python 没法直接「打断」一个正在同步执行的函数，
            只能把它丢到另一个线程，主线程在限定时间内「等」它的结果，
            等不到（超时）就放弃等待、返回错误。

        为什么用 ThreadPoolExecutor 而不是 signal：
            signal.alarm 只在 Unix 上可用，Windows 上会报错；
            ThreadPoolExecutor 跨平台，实现也简单。

        已知限制（W2 简版可接受）：
            超时后无法强杀已在运行的线程（Python 限制），该线程会在后台继续跑完；
            完整方案用进程池 / 容器沙箱（可强杀），留到后续迭代。
        """
        # 创建一个「只有 1 个线程」的线程池，避免工具并发执行时互相干扰。
        executor = ThreadPoolExecutor(max_workers=1)
        try:
            # 把 func 丢进线程池异步执行，返回一个 Future（「未来的结果」占位符）。
            # func(**args)：把字典拆成关键字参数，如 {"a":1,"b":2} -> func(a=1, b=2)
            future = executor.submit(func, **args)
            try:
                # future.result(timeout)：阻塞等待结果，超过 timeout 秒没结果就抛 TimeoutError
                return future.result(timeout=timeout)
            except TimeoutError as exc:
                future.cancel()  # 尚未开始的任务可取消；已运行中的线程无法取消
                # raise ... from exc：抛出新异常，同时保留原始异常链，方便排查
                raise TimeoutError(f"工具调用超时（>{timeout}s）") from exc
        finally:
            # wait=False：不等待后台线程结束，超时后立即返回。
            # 否则 Python 默认会等线程池里的线程全部跑完，「超时」就失去意义了。
            executor.shutdown(wait=False)
