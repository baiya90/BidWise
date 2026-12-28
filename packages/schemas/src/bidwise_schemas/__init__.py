"""共享领域模型（pydantic）：招标需求 / 标书章节 / 评审结果 / 引用。"""

# 「相对导入」：点号开头的 from .harness 表示「从当前包（bidwise_schemas）内部的
# harness 模块」导入，而不是从外部第三方包导入。
# 这样无论这个包被安装到哪个路径，都能正确找到自己包内的模块。
from .harness import Message, Role

# __all__ 定义「from bidwise_schemas import *」时会导出哪些名字。
# 它本质是一份「公开 API 清单」：明确告诉使用者这个包对外提供什么。
# 即使没人用 import *，它也能当作文档，让人一眼看清包的核心入口。
__all__ = ["Message", "Role"]
