"""PermissionManager：按风险等级控制工具调用，危险操作触发人工确认（HITL）。

W2 组件之一。职责边界（重要）：
    - 只做「判断是否放行 + 人工确认」，不执行工具（执行是 ToolRegistry 的事）；
    - safe 自动放行；sensitive / dangerous 需要人工确认（Human-In-The-Loop）。
"""

import logging
from typing import Callable

logger = logging.getLogger(__name__)

# 风险等级 → 决策。用 dict 而不是 if/elif：新增等级时改这里即可，逻辑集中。
#   safe       —— 自动放行（allow）
#   sensitive  —— 需人工确认（confirm）
#   dangerous  —— 需人工确认 + 强烈警告（confirm）
RISK_POLICY: dict[str, str] = {
    "safe": "allow",
    "sensitive": "confirm",
    "dangerous": "confirm",
}


class PermissionManager:
    """权限控制 + HITL。

    两个核心动作：
        1. check            —— 只根据风险等级「判断」是否放行（纯逻辑，无副作用）；
        2. request_confirm  —— 需要确认时「征求」人工意见，返回同意/拒绝。
    """

    def __init__(self, *, confirmer: Callable[[str], bool] | None = None) -> None:
        """构造。

        参数：
            confirmer —— 可注入的「人工确认器」：入参是提示文案，返回是否同意。
                         默认用 input() 读键盘（CLI 场景）。
                         注入假 confirmer 是为了 pytest 测试时不真的等键盘输入。
        """
        # 确认器：默认读键盘，测试时可替换成假实现
        self._confirmer = confirmer if confirmer is not None else self._default_confirmer
        # 审计日志：记录每次确认/拒绝，面试/演示可讲「今天拦了哪些操作」
        self._audit_log: list[dict] = []

    # ------------------------------------------------------------------
    # 判断
    # ------------------------------------------------------------------
    def check(self, risk_level: str) -> str:
        """按风险等级返回 'allow'（放行）或 'confirm'（需确认）。

        fail-safe 原则：未知的风险等级一律按最严格（confirm）处理，
        避免「没识别出风险就放行」导致安全事故。
        """
        if risk_level not in RISK_POLICY:
            logger.warning("未知风险等级 %r，按最严格策略处理（confirm）", risk_level)
            return "confirm"
        return RISK_POLICY[risk_level]

    # ------------------------------------------------------------------
    # 确认
    # ------------------------------------------------------------------
    def request_confirm(
        self,
        tool_name: str,
        args: dict,
        risk_level: str = "sensitive",
    ) -> bool:
        """弹出人工确认，返回 同意(True) / 拒绝(False)。

        参数：
            tool_name  —— 工具名（展示给用户看「要执行什么」）
            args       —— 工具参数（展示给用户看「具体操作对象」）
            risk_level —— 决定警告强度：dangerous 会给出更强的警告文案

        注意：本方法只「征求并记录」意见，不执行工具；
        拒绝后由上层（Harness）决定「不执行」，这里只返回 False。
        """
        # 生成确认提示文案（危险等级越高，警告越强）
        prompt = self._build_prompt(tool_name, args, risk_level)

        # 交给确认器（默认 input，测试可注入）
        approved = self._confirmer(prompt)

        # 留审计日志：面试讲「哪些操作被拦截/放行」时，这是证据
        self._audit_log.append(
            {
                "tool_name": tool_name,
                "args": args,
                "risk_level": risk_level,
                "approved": approved,
            }
        )
        logger.info(
            "HITL 确认：%s(%s) risk=%s -> %s",
            tool_name,
            args,
            risk_level,
            "同意" if approved else "拒绝",
        )
        return approved

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------
    @property
    def audit_log(self) -> list[dict]:
        """返回审计日志副本（供演示/测试断言，外部拿到的是拷贝，不会被误改）。"""
        return list(self._audit_log)

    # ------------------------------------------------------------------
    # 内部：提示文案 + 默认确认器
    # ------------------------------------------------------------------
    @staticmethod
    def _build_prompt(tool_name: str, args: dict, risk_level: str) -> str:
        """生成确认提示。危险等级越高，警告越强。"""
        if risk_level == "dangerous":
            warning = "⚠️  [危险操作] 可能造成不可逆后果，请谨慎！"
        else:
            warning = "⚠️  该操作需要人工确认"
        return f"{warning}\nAgent 要执行 {tool_name}({args})，是否允许？[y/n] "

    @staticmethod
    def _default_confirmer(prompt: str) -> bool:
        """默认确认器：CLI 打印提示并读取 y/n。"""
        answer = input(prompt).strip().lower()
        return answer in ("y", "yes", "是")
