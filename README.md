# 🤖 智能体搜索引擎

基于 DuckDuckGo + LLM 的终端交互智能体搜索工具。LLM 自主判断是否需要搜索、抓取哪些网页、何时回答用户，支持多轮工具调用循环（ReAct）。

## 架构

```
用户输入
    │
    ▼
┌──────────┐    ┌─────────────┐
│  Agent    │───▶│  LLM        │
│  Loop     │    │  (LongCat)  │
│           │◀───│             │
└─────┬─────┘    └─────────────┘
      │ 工具调用 (tool_choice=auto)
      ▼
┌─────────────────────────────┐
│  web_search  │  web_fetch   │
│  (DuckDuckGo)│  (Jina +     │
│              │  readability)│
└─────────────────────────────┘
```

- **web_search**：DuckDuckGo 搜索，无需 API Key，支持重试
- **web_fetch**：网页抓取，Jina Reader API 优先，readability-lxml 兜底；详细模式会显示 Jina 失败原因
- **Agent Loop**：LLM 通过 `tool_choice="auto"` 自主决定调用哪些工具、调用几次，直到给出最终答案

## 安装依赖

```bash
pip install httpx openai ddgs readability-lxml
```

## 使用方式

### 交互模式（推荐）

```bash
python duckduckgo_search.py
```

直接输入问题，LLM 会自动判断是否需要搜索和抓取网页来回答。内置命令：

| 命令 | 说明 |
|------|------|
| `/verbose` | 切换详细模式（显示工具调用过程） |
| `/search` | 仅搜索，不使用 LLM |
| `/fetch` | 仅抓取网页，不使用 LLM |
| `q/quit` | 退出 |

### 命令行模式

```bash
# Agent 模式（LLM 自主搜索+回答）
python duckduckgo_search.py agent "Python 3.13 有什么新特性？"

# 纯搜索
python duckduckgo_search.py "Python 教程" 5

# 纯抓取
python duckduckgo_search.py fetch https://www.python.org/
```

## 配置

所有可编辑配置通过 `.env` 文件管理（已自动加载）：

```env
# LLM 配置
LLM_API_KEY=your_api_key_here
LLM_BASE_URL=https://api.longcat.chat/openai
LLM_MODEL=LongCat-2.0-Preview

# 搜索配置
MAX_ITERATIONS=10
SEARCH_RETRIES=3

# 网络配置
USER_AGENT=Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_2) AppleWebKit/537.36
MAX_REDIRECTS=5
```

复制 `.env.example` 为 `.env` 后修改即可：

```bash
cp .env.example .env
```

### 可选扩展

当前 `web_fetch` 只向 LLM 暴露 `url` 参数，避免模型自行设置内容截断长度。内部仍保留 `max_chars` 截断实现；如果后续需要让模型按上下文预算控制抓取长度，可以把 `max_chars` 加回 `TOOL_DEFINITIONS` 的 `web_fetch.parameters.properties`，并在 `_validate_tool_args()` 中重新允许和校验该参数。

## 示例交互

```
============================================================
  🤖 智能体搜索引擎 (DuckDuckGo + LLM)
============================================================

💬 请输入问题: Python 3.13 有什么新特性？

⏳ 思考中...

🔧 [工具调用] web_search({"query": "Python 3.13 新特性", "count": 5})
📤 [工具结果]
🔍 搜索结果: Python 3.13 新特性
...

🔧 [工具调用] web_fetch({"url": "https://docs.python.org/3.13/whatsnew/3.13.html"})
📤 [工具结果]
📄 网页抓取结果 (来源: Jina Reader API)
...

============================================================
💡 回答:
Python 3.13 的主要新特性包括：
1. **实验性 JIT 编译器** - ...
2. **改进的错误消息** - ...
3. **新的类型注解语法** - ...
...
============================================================
```

## 文件说明

| 文件 | 说明 |
|------|------|
| `duckduckgo_search.py` | 主程序（Agent + 工具 + 交互） |
| `.env` | 配置文件（API Key、模型、搜索参数等） |
| `.env.example` | 配置模板（不含真实 Key，可安全提交） |
| `test_key_openai.py` | API Key 连通性测试 |
| `web_search_migration_guide.md` | 原始迁移指南（架构参考） |
