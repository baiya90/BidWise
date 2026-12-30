"""三组件联动测试：ToolRegistry + PermissionManager + Sandbox。

场景表：
    ① 安全工具直通（safe）
    ② 危险工具 + 人拒绝（dangerous）
    ③ 危险工具 + 人同意 + 命令白名单通过（dangerous 命令）
    ④ 危险工具 + 人同意 + 命令白名单拒绝（dangerous 命令）
    ⑤ 敏感工具 + 人同意（sensitive）

「人工输入」用可注入的 confirmer 来 mock：lambda -> True 模拟「同意」，
lambda -> False 模拟「拒绝」，不需要真的等键盘 input。
"""

import pytest

from bidwise_harness import (
    Harness,
    PermissionDeniedError,
    PermissionManager,
    Sandbox,
    SandboxDeniedError,
    ToolRegistry,
)


def _build_harness(confirmer):
    """构造完整 Harness（tools + permission + sandbox），注册 4 个工具。

    返回 (harness, executed)，其中 executed 用于断言「工具是否真的被执行了」。
    """
    reg = ToolRegistry()

    # ① safe 函数工具
    reg.register("get_weather", lambda city: f"{city}晴，15~22度", risk_level="safe")

    # ② dangerous 函数工具（带计数器，验证是否被执行）
    executed = {"delete_file": 0}

    def delete_file(path):
        executed["delete_file"] += 1
        return f"deleted {path}"

    reg.register("delete_file", delete_file, risk_level="dangerous")

    # ③④ dangerous 命令工具：args 含 "cmd"，实际执行走 Sandbox，这里 func 只是占位
    reg.register("run_cmd", lambda cmd: "placeholder", risk_level="dangerous")

    # ⑤ sensitive 函数工具
    reg.register("write_file", lambda path, content: f"wrote {path}", risk_level="sensitive")

    pm = PermissionManager(confirmer=confirmer)
    sandbox = Sandbox(env="development")
    return Harness(tools=reg, permission=pm, sandbox=sandbox), executed


class TestIntegration:
    def test_scenario1_safe_tool_direct(self):
        """① 安全工具：不问人、不进沙箱、直接执行。"""
        confirm_calls = {"n": 0}

        def confirmer(prompt):
            confirm_calls["n"] += 1
            return True

        h, _ = _build_harness(confirmer)
        result = h.run_tool("get_weather", {"city": "成都"})

        assert result == "成都晴，15~22度"
        assert confirm_calls["n"] == 0  # safe 工具没弹确认

    def test_scenario2_dangerous_rejected(self):
        """② 危险工具 + 人拒绝：不执行。"""
        h, executed = _build_harness(confirmer=lambda p: False)

        with pytest.raises(PermissionDeniedError):
            h.run_tool("delete_file", {"path": "/data/x"})

        assert executed["delete_file"] == 0  # 工具确实没被执行

    def test_scenario3_dangerous_approved_cmd_allowed(self):
        """③ 危险命令 + 人同意 + 命令白名单通过：沙箱放行并执行成功。

        用 echo 代替场景表的 ls：echo 跨平台（Windows cmd 也有），
        能验证「白名单命令放行 → 真正执行」；ls 在 Windows cmd 下不存在会干扰断言。
        """
        h, _ = _build_harness(confirmer=lambda p: True)

        result = h.run_tool("run_cmd", {"cmd": "echo hello"})
        assert "hello" in result  # 沙箱执行成功，返回了 echo 的输出

    def test_scenario4_dangerous_approved_cmd_denied(self):
        """④ 危险命令 + 人同意 + 命令白名单拒绝：抛 SandboxDeniedError。"""
        h, _ = _build_harness(confirmer=lambda p: True)

        with pytest.raises(SandboxDeniedError):
            h.run_tool("run_cmd", {"cmd": "rm -rf /"})

    def test_scenario5_sensitive_approved(self):
        """⑤ 敏感工具 + 人同意：执行，且只弹一次确认。"""
        confirm_calls = {"n": 0}

        def confirmer(prompt):
            confirm_calls["n"] += 1
            return True

        h, _ = _build_harness(confirmer)
        result = h.run_tool("write_file", {"path": "a.txt", "content": "hi"})

        assert result == "wrote a.txt"
        assert confirm_calls["n"] == 1  # sensitive 弹了一次确认
