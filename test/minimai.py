"""W1 验收目标：最小 Agent 闭环。

这个脚本用最小的代码，演示一个 AI Agent 最核心的三种能力，
对应你在 TS 课程里已经会的概念，现在用 Python / LangChain 复刻：

    1. 调大模型（LLM）—— 用 langchain-openai 调 DeepSeek 模型；
    2. 流式输出 —— 边生成边返回，而不是等全部生成完；
    3. Function Calling（工具调用）—— 让模型自主决定调用我们写的函数。

运行前准备：
    - 在项目根目录建 .env，写入一行：DEEPSEEK_API_KEY=sk-xxxx
      （也可用环境变量 DEEPSEEK_API_KEY；未配置时会给出友好提示）

注意（DeepSeek 官方限制）：
    - deepseek-reasoner（深度思考模型）不支持 temperature 与 Function Calling，
      所以「演示 1」用 reasoner 展示思考，「演示 2」用 deepseek-chat 跑工具调用。
"""

# ---------------------------------------------------------------------------
# 一、导入依赖
# ---------------------------------------------------------------------------

# 标准库：用来读取操作系统环境变量（如 DEEPSEEK_API_KEY）
import os

# python-dotenv：把项目根目录下 .env 文件里的内容读进环境变量。
# 这样密钥可以和代码分离，且 .env 已被 .gitignore 忽略，不会进 git。
from dotenv import load_dotenv

# LangChain 的消息类型。一次对话就是由一串「消息」组成的列表：
#   - HumanMessage：用户说的内容（提问）
#   - ToolMessage ：某个工具执行完返回的结果
# 模型自己生成的内容则是 AIMessage（由库内部构造，这里不直接 import）。
from langchain_core.messages import HumanMessage, ToolMessage

# @tool 装饰器：把一个普通 Python 函数「包装」成模型可调用的工具。
# 它会读取函数的签名和 docstring，自动生成 JSON Schema 告诉模型这个工具怎么用。
from langchain_core.tools import tool

# ChatOpenAI：LangChain 里封装 OpenAI 兼容接口的聊天模型类。
# DeepSeek 官方提供了 OpenAI 兼容的 HTTP 接口，所以直接用这个类就能调 DeepSeek。
from langchain_openai import ChatOpenAI

# 在 import 之后立即加载 .env（如果存在），让后续 os.getenv 能读到密钥。
# 找不到 .env 也不会报错，只是静默跳过。
load_dotenv()

# ---------------------------------------------------------------------------
# 二、模型配置（集中用环境变量管理，便于切换，避免硬编码）
# ---------------------------------------------------------------------------

# DeepSeek 的 OpenAI 兼容接口地址。默认值可被环境变量覆盖。
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")

# API Key：优先读 DEEPSEEK_API_KEY，读不到再回退到 OPENAI_API_KEY。
# 注意：Key 只从环境变量读取，绝不硬编码在代码里（安全红线）。
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY") or os.getenv("OPENAI_API_KEY")

# deepseek-chat：DeepSeek 的普通对话模型（V3），支持 Function Calling。
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# deepseek-reasoner：DeepSeek 的深度思考/推理模型（R1），会先输出思考过程再给答案，
# 但它不支持 Function Calling 和 temperature。
DEEPSEEK_REASONER_MODEL = os.getenv("DEEPSEEK_REASONER_MODEL", "deepseek-reasoner")


# ---------------------------------------------------------------------------
# 三、构建模型的工厂函数
# ---------------------------------------------------------------------------

def _build_llm(*, enable_thinking: bool = False) -> ChatOpenAI:
    """按需构造一个 ChatOpenAI 实例。

    参数：
        enable_thinking：是否开启深度思考。
            - True  -> 用 deepseek-reasoner（会返回思考过程）
            - False -> 用 deepseek-chat（普通模型，可做工具调用）

    为什么拆成两个分支：reasoner 不支持 temperature 和 Function Calling，
    如果给 reasoner 传 temperature 参数，DeepSeek 会直接报错。
    """
    # 先做「前置校验」：没有 Key 就立刻报错，避免发出一个注定失败的请求，
    # 也避免错误信息难以理解。
    if not DEEPSEEK_API_KEY:
        raise RuntimeError(
            "缺少 API Key：请在项目根目录创建 .env 并写入 "
            "DEEPSEEK_API_KEY=sk-xxxx（或设置同名环境变量）"
        )

    if enable_thinking:
        # 深度思考分支：不传 temperature（reasoner 不支持）。
        return ChatOpenAI(
            model=DEEPSEEK_REASONER_MODEL,
            api_key=DEEPSEEK_API_KEY,
            base_url=DEEPSEEK_BASE_URL,
        )

    # 普通对话分支：temperature 控制随机性。
    #   0.0 = 最确定（几乎每次结果都一样），1.0 = 最随机（更有创造性）。
    #   0.7 是一个比较平衡的取值。
    return ChatOpenAI(
        model=DEEPSEEK_MODEL,
        api_key=DEEPSEEK_API_KEY,
        base_url=DEEPSEEK_BASE_URL,
        temperature=0.7,
    )


# ---------------------------------------------------------------------------
# 四、定义一个工具（Function Calling 的核心）
# ---------------------------------------------------------------------------

@tool
def get_weather(city: str) -> str:
    """查询指定城市的实时天气。

    注意：这个 docstring 很重要！@tool 会把它当作「给模型看的工具说明」，
    模型就是靠这段文字理解这个工具是干什么的、什么时候该调用。
    而 `city: str` 这个类型注解，会被转成 JSON Schema 告诉模型参数长什么样。
    """
    # 这里先用一个写死的字典模拟天气查询。真实项目里会替换成调用天气 API。
    weather = {
        "成都": "成都今天晴，15~22 摄氏度，适合出行。",
        "北京": "北京今天多云，-2~5 摄氏度，注意保暖。",
    }
    # dict.get(key, default)：查得到就返回对应值，查不到返回兜底文案。
    return weather.get(city, f"{city} 今天晴，20 摄氏度（示例数据）。")


# ---------------------------------------------------------------------------
# 五、演示 1：深度思考 + 流式输出
# ---------------------------------------------------------------------------

def demo_reasoning_streaming(llm: ChatOpenAI) -> None:
    """演示 1：用 deepseek-reasoner 流式输出，并把思考过程和最终回答分开打印。

    学习要点：
        - llm.stream(...) 返回一个「迭代器」，每吐出一个 chunk（一小段文字），
          我们就立刻能拿到，这就是「流式」——不用等整段生成完。
        - 每个 chunk 有两个关键信息：
            * chunk.content                        -> 正文内容（最终答案）
            * chunk.additional_kwargs["reasoning_content"] -> DeepSeek 的思考过程
    """
    print("===== 演示 1：深度思考（deepseek-reasoner）=====")

    # 分别收集思考过程和最终答案。reasoner 会「先思考、后回答」，
    # 在流式过程中思考片段会先到，答案片段后到，这里边收边归类。
    reasoning_parts: list[str] = []
    answer_parts: list[str] = []

    # 用一个「需要推理」的问题，才能明显看到思考过程。
    # 如果只是「解释 RAG」这种知识问答，思考内容会非常短。
    for chunk in llm.stream("9.11 和 9.9 哪个大？为什么？"):
        # additional_kwargs 是模型返回的「额外字段」集合。
        # DeepSeek 把思考过程放在 reasoning_content 这个字段里。
        reasoning = chunk.additional_kwargs.get("reasoning_content")
        if reasoning:
            reasoning_parts.append(reasoning)

        # content 是正文（最终回答）的增量文本。
        content = chunk.content
        if content:
            answer_parts.append(content)

    # 思考过程与最终回答分开打印，便于对照学习。
    if reasoning_parts:
        print("【思考过程】")
        print("".join(reasoning_parts))   # 把收集到的碎片拼接成完整文本
        print()
    else:
        print("【思考过程】（本次未捕获到 reasoning_content，可能模型未启用深度思考）")

    print("【最终回答】")
    print("".join(answer_parts))
    print()


# ---------------------------------------------------------------------------
# 六、演示 2：Function Calling（工具调用）
# ---------------------------------------------------------------------------

def demo_tool_calling(llm: ChatOpenAI) -> None:
    """演示 2：让模型自主决定调用 get_weather 工具。

    学习要点：Function Calling 是一个「两轮」的过程 ——

        第一轮：把工具「挂」到模型上（bind_tools），问它「成都天气」。
               模型不会直接回答，而是返回一个 tool_calls 请求，
               表示「我想调用 get_weather，参数 city=成都」。

        中间：我们自己执行这个工具，拿到真实结果。

        第二轮：把工具结果作为 ToolMessage 回传给模型，
               模型基于结果生成最终回答。
    """
    print("===== 演示 2：工具调用（Function Calling）=====")

    # bind_tools：把工具列表「绑定」到模型上。
    # 绑定后，模型在需要时会在回复里给出 tool_calls，而不是直接作答。
    llm_with_tools = llm.bind_tools([get_weather])

    # messages 就是「对话历史」。先放一条用户消息。
    # 后续每一轮都要把历史完整传回去（大模型本身是无状态的）。
    messages = [HumanMessage(content="成都今天天气怎么样？")]

    # ---- 第一轮：模型决定是否调用工具 ----
    resp = llm_with_tools.invoke(messages)
    messages.append(resp)  # 把模型的回复也追加进历史

    # 如果模型认为不需要调用工具，会直接给出文字答案，此时 tool_calls 为空。
    if not resp.tool_calls:
        print(f"模型未调用工具，直接回答：{resp.content}")
        return

    # ---- 中间：逐个执行模型请求的工具 ----
    for tc in resp.tool_calls:
        # 每个 tool_call 是一个字典：{"name": 工具名, "args": 参数字典, "id": 唯一标识}
        print(f"模型决定调用工具：{tc['name']}({tc['args']})")

        # 真正执行工具，拿到结果（这里就是查字典）。
        tool_result = get_weather.invoke(tc["args"])
        print(f"工具返回：{tool_result}")

        # 用 ToolMessage 把结果回传，tool_call_id 用来和上面的调用「对上号」。
        messages.append(ToolMessage(content=str(tool_result), tool_call_id=tc["id"]))

    # ---- 第二轮：把工具结果交给模型，得到最终回答 ----
    final = llm_with_tools.invoke(messages)
    print(f"最终回答：{final.content}")


# ---------------------------------------------------------------------------
# 七、入口
# ---------------------------------------------------------------------------

def main() -> None:
    # 构建两个模型实例：一个开启深度思考，一个普通。
    # 放在 try 里是为了把「缺 Key」这类配置错误转成友好提示，而不是甩一堆堆栈。
    try:
        reasoning_llm = _build_llm(enable_thinking=True)
        chat_llm = _build_llm(enable_thinking=False)
    except RuntimeError as exc:
        print(f"[配置错误] {exc}")
        return

    demo_reasoning_streaming(reasoning_llm)   # 演示 1：深度思考
    demo_tool_calling(chat_llm)               # 演示 2：工具调用
    print("\n最小闭环跑通 ✅")


# 标准写法：只有直接运行本文件时才执行 main()；
# 被别的模块 import 时不会自动运行（便于复用）。
if __name__ == "__main__":
    main()
