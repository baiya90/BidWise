"""ToolRegistry 测试：超时、重试、幂等（含「失败不缓存」关键场景）、职责边界。

对应 ToolRegistry 的四项核心能力，与「只管过程稳不稳、不管能不能做」的职责边界。
"""

import time

import pytest

from bidwise_harness.tools import ToolRegistry


class TestTimeout:
    def test_default_timeout_is_10_seconds(self):
        """默认超时 10 秒（白盒验证注册表里的默认值）。"""
        reg = ToolRegistry()
        reg.register("t", lambda: "ok")
        assert reg._registry["t"]["timeout"] == 10

    def test_timeout_aborts_instead_of_waiting(self):
        """超时即放弃：函数 sleep 0.3s、timeout 0.05s，invoke 应在 ~0.05s 返回，
        而不是傻等到函数跑完（0.3s）。
        """
        def slow():
            time.sleep(0.3)
            return "done"

        reg = ToolRegistry()
        reg.register("slow", slow, timeout=0.05, max_retries=0)

        start = time.time()
        with pytest.raises(RuntimeError):
            reg.invoke("slow", {})
        elapsed = time.time() - start

        assert elapsed < 0.25  # 远小于 sleep 的 0.3s，说明超时后没傻等


class TestRetry:
    def test_retries_until_success(self):
        """前 3 次失败、第 4 次成功：总共执行 4 次（1 初始 + 3 重试）。"""
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 4:
                raise ValueError(f"第{calls['n']}次失败")
            return "第 4 次成功"

        reg = ToolRegistry()
        reg.register("flaky", flaky, max_retries=3)
        assert reg.invoke("flaky", {}) == "第 4 次成功"
        assert calls["n"] == 4

    def test_gives_up_after_max_retries(self):
        """一直失败：执行 4 次（1 初始 + 3 重试）后抛 RuntimeError。"""
        calls = {"n": 0}

        def always_fail():
            calls["n"] += 1
            raise ValueError("总是失败")

        reg = ToolRegistry()
        reg.register("always_fail", always_fail, max_retries=3)
        with pytest.raises(RuntimeError):
            reg.invoke("always_fail", {})
        assert calls["n"] == 4


class TestIdempotency:
    def test_success_is_cached(self):
        """成功结果被缓存：同 call_id 只真正执行一次。"""
        count = {"n": 0}

        def counter():
            count["n"] += 1
            return f"count={count['n']}"

        reg = ToolRegistry()
        reg.register("counter", counter)
        assert reg.invoke("counter", {}, call_id="id-1") == "count=1"
        assert reg.invoke("counter", {}, call_id="id-1") == "count=1"
        assert count["n"] == 1

    def test_failure_is_not_cached(self):
        """关键 bug 场景：失败不缓存，同 call_id 第二次能重试成功。

        若实现错误地把失败也缓存了，第二次同 call_id 会直接返回失败，
        导致「永远无法重试成功」的死锁。
        """
        state = {"n": 0}

        def flaky_once():
            state["n"] += 1
            if state["n"] == 1:
                raise ValueError("第一次失败")
            return "第二次成功"

        reg = ToolRegistry()
        reg.register("flaky_once", flaky_once, max_retries=0)  # 不重试，第一次直接失败

        with pytest.raises(RuntimeError):
            reg.invoke("flaky_once", {}, call_id="same-id")

        # 第二次同 call_id：失败没被缓存，应重新执行并成功
        assert reg.invoke("flaky_once", {}, call_id="same-id") == "第二次成功"
        assert state["n"] == 2


class TestResponsibilityBoundary:
    def test_only_manages_execution_process(self):
        """职责边界：只有注册/调用/查询，没有任何鉴权/权限/沙箱方法。"""
        reg = ToolRegistry()
        public = {m for m in dir(reg) if not m.startswith("_")}
        assert public == {"register", "invoke", "get_risk_level", "list_tools"}
