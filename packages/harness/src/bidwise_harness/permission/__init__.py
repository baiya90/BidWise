"""权限 + HITL：危险操作人工确认。"""

# 相对导入：从当前包（bidwise_harness.permission）内部的 permission 模块导入。
# 对外只暴露 PermissionManager 和 RISK_POLICY 两个名字。
from .permission import RISK_POLICY, PermissionManager

__all__ = ["PermissionManager", "RISK_POLICY"]
