# DuckDuckGo 搜索工具剩余优化方向

以下优化项不包含已经完成的改动：工具参数校验、删除“强制流程”描述、同轮工具调用并发执行。

## 高优先级

### 增强 tool arguments 解析容错

当前 `agent_loop()` 中直接使用 `json.loads(tool_call.function.arguments)` 解析模型传入参数。如果模型返回了非法 JSON，会中断当前调用流程。

建议：
- 捕获 `json.JSONDecodeError`。
- 将解析错误作为对应 `tool_call_id` 的 tool result 返回给模型。
- 让模型有机会在下一轮重新生成合法参数。

### 避免吞掉 Jina 抓取错误

`_fetch_jina()` 当前失败时直接返回 `None`，会让代码进入 readability 兜底，但丢失 Jina 失败原因。

建议：
- 在 verbose 模式下打印或返回 Jina 失败原因。
- 区分限流、网络错误、JSON 解析失败、无正文等情况。
- 保留兜底逻辑，但让排查问题更容易。

### 控制 LLM 上下文膨胀

`web_fetch` 默认最多返回 30000 字符，多次抓取后 `messages` 会快速膨胀，影响速度、成本和稳定性。

建议：
- 增加会话级总字符预算。
- 对抓取内容做正文裁剪，只保留标题、关键段落和来源链接。
- 对超长网页先摘要，再把摘要放入后续上下文。
- 对重复 URL 或重复内容做去重。

## 中优先级

### 复用 HTTP Client

当前 `_fetch_jina()` 和 `_fetch_readability()` 每次请求都会创建新的 `httpx.AsyncClient`。

建议：
- 在 agent 会话级别创建共享 client。
- 将 client 传入抓取函数，复用连接池。
- 对 CLI 的单次 fetch/search 保持简单封装。

### 搜索结果结构化

`tool_search()` 现在返回面向人类阅读的纯文本。模型可以使用，但后续扩展不方便。

建议：
- 内部使用结构化结果，例如 list[dict]。
- 输出给模型时再格式化成 Markdown。
- 为后续 URL 去重、自动抓取、来源引用打基础。

### 提升网页正文提取质量

当前 HTML 转 Markdown 主要依赖正则和 readability，复杂页面可能提取不完整或格式较差。

建议：
- 引入更稳健的 HTML 清洗策略。
- 保留标题、段落、列表和链接。
- 过滤导航、页脚、广告、脚本残留内容。

## 可维护性

### 拆分模块

当前一个文件包含配置、工具定义、工具实现、Agent 主循环和 CLI 逻辑。

建议拆分为：
- `config.py`
- `tools/search.py`
- `tools/fetch.py`
- `agent.py`
- `cli.py`

### 集中管理配置

环境变量读取分散在文件顶部，整数配置如果填错会直接抛异常。

建议：
- 引入 `Config` dataclass。
- 集中处理默认值、类型转换和非法配置提示。
- 将范围限制配置化，例如 `FETCH_MAX_CHARS_MAX`。

### 区分人类输出和模型上下文

当前工具结果包含大量 emoji 和终端友好的格式，这对 CLI 友好，但不一定适合作为模型上下文。

建议：
- 工具内部返回结构化结果。
- CLI 层负责美化输出。
- Agent 层使用稳定的 Markdown 或 JSON 文本。

## 测试建议

优先补以下测试：
- `_validate_url()` 的合法 URL、非法 scheme、缺少域名等情况。
- `_validate_tool_args()` 的默认值、类型转换、范围 clamp、未知字段。
- `agent_loop()` 的 tool argument JSON 解析失败分支。
- 同轮多个 tool call 的执行结果顺序是否保持不变。
- `_to_markdown()` 对标题、链接、列表、脚本和样式标签的处理。
