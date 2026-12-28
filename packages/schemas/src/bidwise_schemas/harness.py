"""Harness 治理层共享的数据模型（W2）。

这个模块只放「跨组件共享」的最小数据结构。
领域模型（招标需求、标书章节、评审结果、引用）另放模块，不混在这里。
"""

# ---------------------------------------------------------------------------
# 导入
# ---------------------------------------------------------------------------

# Literal：让一个变量只能取「指定的几个字面量」之一。
# 例如 Literal["system", "human", "ai", "tool"] 表示只接受这四个字符串，
# 写别的值（如 "foo"）时，静态类型检查会报错，pydantic 运行时也会拦截。
from typing import Literal

# pydantic：Python 最主流的数据校验 / 序列化库。
#   - BaseModel：数据模型的基类，继承它就能自动获得「校验 + 序列化」能力；
#   - Field：给字段加元信息（描述、默认值、校验规则），也会生成进 JSON Schema。
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 类型定义
# ---------------------------------------------------------------------------

# 消息角色：system（系统提示，永不裁剪）/ human（用户）/ ai（模型）/ tool（工具结果）。
# 用「类型别名」统一管理四种角色：以后凡是要写角色字符串的地方都用 Role，
# 好处是改一处即可，且类型检查能兜住拼写错误。
Role = Literal["system", "human", "ai", "tool"]


class Message(BaseModel):
    """一条上下文消息，ContextManager 用它管理对话历史。

    为什么用 pydantic 的 BaseModel，而不是普通 dict：
        1. 类型校验 —— role 只能取四种值之一，传错在实例化时立刻报错（fail-fast）；
        2. 可序列化 —— checkpoint 存 SQLite 时能直接 .model_dump() 转成 dict；
        3. IDE 补全 —— 字段是显式属性（msg.role），不像 dict["xxx"] 那样容易拼错。

    W3 集成 LangGraph 时的映射关系（到那时无需改这里的字段）：
        system -> SystemMessage
        human  -> HumanMessage
        ai     -> AIMessage
        tool   -> ToolMessage
    """

    # role 字段：类型是 Role（上面定义的 Literal 四种），description 会进 JSON Schema
    role: Role = Field(description="消息角色：system/human/ai/tool")
    # content 字段：消息正文
    content: str = Field(description="消息内容")
