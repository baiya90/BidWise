"""W2 Harness 测试。

覆盖两个目标：
    1. PermissionManager 职责边界 —— check / request_confirm 只返回结论、不执行工具；
    2. Harness 连接 —— safe 直接执行；dangerous 同意执行、拒绝不执行。
"""

import pytest

from bidwise_harness import Harness, PermissionDeniedError, PermissionManager, ToolRegistry


# ---------------------------------------------------------------------------
# 一、PermissionManager 职责边界：只返回结论，不执行工具
# ---------------------------------------------------------------------------
class TestPermissionBoundary:
    def test_check_returns_only_a_decision(self):
        """check 只返回 'allow' / 'confirm' 字符串，而不是工具执行结果。"""
        pm = PermissionManager()
        assert pm.check("safe") == "allow"
        assert pm.check("sensitive") == "confirm"
        assert pm.check("dangerous") == "confirm"
        # fail-safe：未知风险等级默认最严格
        assert pm.check("unknown") == "confirm"

    def test_request_confirm_returns_only_a_bool(self):
        """request_confirm 只返回 True / False。"""
        pm_yes = PermissionManager(confirmer=lambda p: True)
        pm_no = PermissionManager(confirmer=lambda p: False)
        assert pm_yes.request_confirm("t", {}) is True
        assert pm_no.request_confirm("t", {}) is False

    def test_check_and_confirm_do_not_execute_tools(self):
        """验证调用 check / request_confirm 不会真的执行任何工具（无副作用）。"""
        state = {"n": 0}

        def tool():
            state["n"] += 1
            return "ran"

        reg = ToolRegistry()
        reg.register("tool", tool)

        pm = PermissionManager(confirmer=lambda p: True)
        pm.check("dangerous")
        pm.request_confirm("tool", {}, "dangerous")

        # 工具一次都没被执行
        assert state["n"] == 0


# ---------------------------------------------------------------------------
# 二、Harness 连接：safe 直接执行；dangerous 同意执行、拒绝不执行
# ---------------------------------------------------------------------------
class TestHarnessConnection:
    def _make_harness(self, confirmer) -> Harness:
        """构造一个 Harness：注册一个 safe 工具和一个 dangerous 工具。"""
        reg = ToolRegistry()
        reg.register("add", lambda a, b: a + b, risk_level="safe")
        reg.register("delete_file", lambda path: f"deleted {path}", risk_level="dangerous")
        pm = PermissionManager(confirmer=confirmer)
        return Harness(tools=reg, permission=pm)

    def test_safe_tool_runs_without_confirmation(self):
        """safe 工具：直接执行，不触发人工确认。"""
        confirm_calls = {"n": 0}

        def confirmer(prompt):
            confirm_calls["n"] += 1
            return True

        h = self._make_harness(confirmer)
        assert h.run_tool("add", {"a": 1, "b": 2}) == "3"
        assert confirm_calls["n"] == 0  # 确认器一次都没被调用

    def test_dangerous_tool_approved_runs(self):
        """dangerous 工具：人工确认同意后执行。"""
        h = self._make_harness(confirmer=lambda p: True)
        assert h.run_tool("delete_file", {"path": "/data/x"}) == "deleted /data/x"

    def test_dangerous_tool_rejected_raises(self):
        """dangerous 工具：人工拒绝后抛 PermissionDeniedError，不执行。"""
        executed = {"n": 0}

        def delete_file(path):
            executed["n"] += 1
            return f"deleted {path}"

        reg = ToolRegistry()
        reg.register("delete_file", delete_file, risk_level="dangerous")
        pm = PermissionManager(confirmer=lambda p: False)  # 总是拒绝
        h = Harness(tools=reg, permission=pm)

        with pytest.raises(PermissionDeniedError):
            h.run_tool("delete_file", {"path": "/data/x"})

        assert executed["n"] == 0  # 工具确实没被执行
