# Harness 治理层 · 设计与实现文档

> 项目：BidWise Agent（智能投标助手）
> 模块：`packages/harness` —— 自研轻量治理层（全项目含金量最高）
> 阶段：W2 进行中（已完成 Message / ToolRegistry / PermissionManager）
> 用途：设计思路 + 代码实现 + 注释 + Python 语法讲解（学习笔记 + 设计文档）

---

## 1. Harness 是什么

Harness 是介于 **Agent 和「工具/环境」之间**的治理层。Agent 所有"碰工具、碰文件、碰数据库"的动作，都必须先经过 Harness，由它负责五件事：

| 组件 | 职责 | 状态 |
|---|---|---|
| `ContextManager` | 上下文管理（消息 + 裁剪/压缩） | 待实现 |
| `ToolRegistry` | 工具封装（超时 / 重试 / 幂等） | ✅ 已完成 |
| `PermissionManager` | 权限控制 + HITL（人工确认） | ✅ 已完成 |
| `Sandbox` | 执行隔离（危险命令受限执行） | 待实现 |
| `CheckpointManager` | 状态持久化 + 失败恢复 | 待实现 |

**核心原则**：Agent 不能绕过 Harness，工具调用必须走统一入口。

---

## 2. 整体架构与调用链

```
┌───────────────────────────────────────────┐
│        Agent 层（W3 用 LangGraph 实现）      │
│        规划 → 检索 → 生成 → 评审            │
└──────────────────┬────────────────────────┘
                   │ 调用工具
┌──────────────────▼────────────────────────┐
│              Harness 治理层                 │
│  Context / Tools / Permission / Sandbox    │
│              / Checkpoint                  │
└──────────────────┬────────────────────────┘
                   │ 统一出口
┌──────────────────▼────────────────────────┐
│     工具 / 文件系统 / 数据库 / 外部 API       │
└────────────────────────────────────────────┘
```

**一次工具调用的完整链路（`Harness.run_tool`）**：

```
1. PermissionManager.check(risk_level)   ← 权限判断
2. ToolRegistry.invoke(...)              ← 统一调用（内部：dangerous 交 Sandbox）
3. ContextManager.add_message(result)    ← 结果进上下文
4. 返回结果
```

---

## 3. 目录结构

```
packages/harness/src/bidwise_harness/
├── __init__.py       # 包入口（后续导出五组件 + Harness）
├── tools/
│   ├── tools.py      # ToolRegistry
│   └── __init__.py
├── permission/
│   ├── permission.py # PermissionManager
│   └── __init__.py
├── context/          # ContextManager（待实现）
├── sandbox/          # Sandbox（待实现）
└── checkpoint/       # CheckpointManager（待实现）
```

---

## 4. 组件详解

### 4.1 Message 数据模型（`packages/schemas/src/bidwise_schemas/harness.py`）

**设计思路**：上下文消息（对话历史）的统一格式。放在 `schemas` 包（共享数据模型底座），用 pydantic 定义。之所以"数据先行"——tools 的结果、permission 的日志，最终都要变成"消息"进 Context，先定好数据结构，后续组件不用返工。

**代码实现**：

```python
"""Harness 治理层共享的数据模型（W2）。"""

from typing import Literal
from pydantic import BaseModel, Field

# 消息角色：system（系统提示，永不裁剪）/ human（用户）/ ai（模型）/ tool（工具结果）
Role = Literal["system", "human", "ai", "tool"]


class Message(BaseModel):
    """一条上下文消息，ContextManager 用它管理对话历史。"""

    role: Role = Field(description="消息角色：system/human/ai/tool")
    content: str = Field(description="消息内容")
```

**本组件用到的 Python 知识点**：

- `Literal["a", "b"]`：把取值限定为几个字面量，配合 pydantic 运行时校验 + 静态类型检查。
- `BaseModel`：pydantic 的模型基类，继承即获得「自动校验 + 序列化（`.model_dump()`）」。
- `Field(...)`：给字段加元信息，`description` 会生成进 JSON Schema。

---

### 4.2 ToolRegistry（`tools/tools.py`）

**设计思路**：统一注册工具，给每次调用加「超时、重试、幂等」三件套。职责边界很窄——**不管鉴权**（PermissionManager 的事）、**不管隔离**（Sandbox 的事）。

三个核心能力：

1. **超时**：用 `ThreadPoolExecutor` 在子线程执行工具，主线程 `future.result(timeout)` 等结果，超时即放弃（`signal.alarm` 在 Windows 不可用，故不用）。
2. **重试**：失败/超时后最多重试 `max_retries` 次。
3. **幂等**：同一 `call_id` 只真正执行一次，**只缓存成功结果**（失败不缓存，允许重试）。

**核心代码（`invoke` + 超时实现）**：

```python
def invoke(self, name: str, args: dict, call_id: str = None) -> str:
    tool = self._registry.get(name)
    if tool is None:
        raise KeyError(f"未注册的工具：{name!r}")

    # 幂等：同 call_id 且上次成功 → 直接返回缓存
    if call_id is not None and call_id in self._idempotency_cache:
        return self._idempotency_cache[call_id]

    func, timeout, max_retries = tool["func"], tool["timeout"], tool["max_retries"]

    last_error = None
    for attempt in range(1, max_retries + 2):   # 1 次初始 + max_retries 次重试
        try:
            result = self._call_with_timeout(func, args, timeout)
        except Exception as exc:                 # 工具异常类型不可预知，兜住后重试
            last_error = exc
            continue
        result_str = str(result)
        if call_id is not None:
            self._idempotency_cache[call_id] = result_str   # 只缓存成功
        return result_str

    raise RuntimeError(f"工具 {name!r} 重试 {max_retries} 次后仍失败：{last_error}")


@staticmethod
def _call_with_timeout(func, args, timeout):
    executor = ThreadPoolExecutor(max_workers=1)
    try:
        future = executor.submit(func, **args)      # 丢子线程执行
        try:
            return future.result(timeout=timeout)   # 限时等待
        except TimeoutError as exc:
            future.cancel()
            raise TimeoutError(f"工具调用超时（>{timeout}s）") from exc
    finally:
        executor.shutdown(wait=False)               # 超时后立即返回，不等后台线程
```

**本组件用到的 Python 知识点**：

- `Callable[..., Any]`：可调用对象（参数不限、返回任意）。
- 参数里单独的 `*`：其后的参数只能用关键字传，防顺序传错。
- `func(**args)`：把字典拆成关键字参数，`{"a":1,"b":2}` → `func(a=1, b=2)`。
- `ThreadPoolExecutor` / `Future`：子线程 + 限时等待，实现超时。
- `raise ... from exc`：抛新异常并保留原始异常链。
- `with` 上下文管理器：`executor.shutdown()` 在退出时自动调用。

---

### 4.3 PermissionManager（`permission/permission.py`）

**设计思路**：按风险等级判断是否放行，危险操作触发人工确认（HITL）。**只判断 + 确认，不执行工具**。

关键设计：

1. **fail-safe**：未知风险等级默认 `confirm`（最严格），避免"没识别出风险就放行"。
2. **可注入的确认器**：`__init__` 接受 `confirmer` 回调，默认 `input()`；注入假实现后测试不用真等键盘。
3. **审计日志**：每次确认/拒绝都留痕，面试可讲"今天拦了哪些操作"。

**核心代码**：

```python
RISK_POLICY: dict[str, str] = {
    "safe": "allow",        # 自动放行
    "sensitive": "confirm", # 需人工确认
    "dangerous": "confirm", # 需人工确认 + 强烈警告
}


class PermissionManager:
    def __init__(self, *, confirmer=None):
        self._confirmer = confirmer if confirmer is not None else self._default_confirmer
        self._audit_log: list[dict] = []

    def check(self, risk_level: str) -> str:
        if risk_level not in RISK_POLICY:
            return "confirm"          # fail-safe
        return RISK_POLICY[risk_level]

    def request_confirm(self, tool_name, args, risk_level="sensitive") -> bool:
        prompt = self._build_prompt(tool_name, args, risk_level)
        approved = self._confirmer(prompt)          # 默认 input()，测试可注入
        self._audit_log.append({...})               # 留审计日志
        return approved

    @staticmethod
    def _default_confirmer(prompt: str) -> bool:
        return input(prompt).strip().lower() in ("y", "yes", "是")
```

**本组件用到的 Python 知识点**：

- `@staticmethod`：不依赖实例（`self`）的方法，挂在类上便于归类。
- `@property`：把方法变成"只读属性"，`pm.audit_log` 像访问字段一样用。
- `confirmer if ... else ...`：条件表达式（三元）。
- 依赖注入：把"读键盘"这个副作用外置，换成可替换的参数，是**可测试性**的关键技巧。

---

### 4.4 ~ 4.6 待实现组件（设计要点）

| 组件 | 核心设计 |
|---|---|
| `ContextManager` | 消息列表 + 裁剪（system 永不裁、最近 N 条保留、只裁中间最旧）+ 中文 token 估算 |
| `Sandbox` | 危险命令走 `run_isolated`（subprocess + 工作目录限制 + 超时），作为 ToolRegistry 的执行后端 |
| `CheckpointManager` | SQLite 持久化，`resume` 返回下一个待执行步骤，复用已完成步骤的 `state[step]` |

---

## 5. Python 语法知识点汇总（速查）

| 知识点 | 说明 | 出处 |
|---|---|---|
| 类型注解 | `dict[str, Any]`、`list[str]`、`X \| None` | tools.py / permission.py |
| `Literal` | 限定字面量取值 | schemas/harness.py |
| pydantic `BaseModel`/`Field` | 数据校验 + 序列化 | schemas/harness.py |
| `*` 关键字参数 | 强制关键字传参 | register / __init__ |
| `**args` 解包 | 字典 → 关键字参数 | `func(**args)` |
| `@staticmethod` / `@property` | 方法装饰器 | permission.py |
| `try/except` + `raise from` | 异常捕获 + 异常链 | invoke / _call_with_timeout |
| `with` 上下文管理器 | 自动清理资源 | _call_with_timeout |
| `ThreadPoolExecutor` / `Future` | 线程池 + 限时等待（超时） | _call_with_timeout |
| `logging` | 分级日志（代替 print） | 全局 |
| 相对导入 `from .x import` | 包内导入 | 各 __init__.py |
| `__all__` | 公开 API 清单 | 各 __init__.py |
| f-string `!r` | 用 repr 显示（字符串带引号） | 报错信息 |

---

## 6. 设计原则总结（面试要点）

1. **职责单一**：每个组件只做一件事，边界清晰（ToolRegistry 不管鉴权、Permission 不执行工具）。
2. **fail-safe**：未知情况按最严格处理（权限默认拒绝）。
3. **可测试性**：副作用（读键盘）外置成可注入参数。
4. **只缓存成功**：幂等不能把"失败"也缓存住。
5. **数据先行**：先定好 Message 模型，再写组件，避免返工。
