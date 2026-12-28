"""Harness：统一入口，把各组件串成一条安全的工具调用链。

W2 阶段：先串起 tools + permission，跑通「权限判断 → 执行」这一段；
context / sandbox / checkpoint 待实现后逐个接入。
"""

import logging

from .permission import PermissionManager
from .tools import ToolRegistry

logger = logging.getLogger(__name__)


class PermissionDeniedError(Exception):
    """工具调用被权限策略（人工确认）拒绝时抛出。

    为什么用异常而不是返回一个魔法字符串（如 "操作被拒绝"）：
        异常能让上层明确区分「被拒绝」和「工具正常返回了这句话」，
        测试断言也更清晰（pytest.raises）。
    """


class Harness:
    """Agent 调工具的唯一切入点。

    当前只串起 tools + permission，实现 run_tool 的「权限判断 → 执行」；
    context / sandbox / checkpoint 待实现后逐个接入（对应文档第 4 节完整链路）。
    """

    def __init__(
        self,
        tools: ToolRegistry | None = None,
        permission: PermissionManager | None = None,
    ) -> None:
        # 依赖注入：默认各建一个实例；测试时可传入配置好的实例
        self.tools = tools if tools is not None else ToolRegistry()
        self.permission = permission if permission is not None else PermissionManager()
        # 待实现后接入：
        #   self.context = ContextManager()
        #   self.sandbox = Sandbox()
        #   self.checkpoint = CheckpointManager()

    def run_tool(self, tool_name: str, args: dict, call_id: str = None) -> str:
        """Agent 调工具的唯一切入点，当前实现「权限 → 执行」两段：

        1. 查工具风险等级（tools.get_risk_level）
        2. 权限判断（permission.check）
        3. 需确认时人工确认（permission.request_confirm），拒绝则抛 PermissionDeniedError
        4. 统一执行（tools.invoke：超时/重试/幂等）

        （context.add_message / sandbox / checkpoint.save 待接入）
        """
        # 1. 查风险等级（未注册的工具在这里抛 KeyError）
        risk_level = self.tools.get_risk_level(tool_name)

        # 2. 权限判断：safe -> allow，直接放行；其余 -> confirm，进入确认
        decision = self.permission.check(risk_level)

        # 3. 需要确认 → 征求人工意见；拒绝则不执行
        if decision == "confirm":
            approved = self.permission.request_confirm(tool_name, args, risk_level)
            if not approved:
                logger.warning("工具 %s(%s) 被人工拒绝，不执行", tool_name, args)
                raise PermissionDeniedError(f"操作被拒绝：{tool_name}({args})")

        # 4. 放行 → 统一执行（超时/重试/幂等由 ToolRegistry 保证）
        return self.tools.invoke(tool_name, args, call_id=call_id)
