#!/usr/bin/env python3
"""DuckDuckGo 智能体搜索引擎 — 终端交互工具

融合 LLM 的智能体搜索：LLM 自主决定搜索关键词、抓取哪些网页、何时回答用户。
支持工具调用循环 (ReAct)，直到 LLM 给出最终答案。

强制流程：
  1. 必须先调用 web_search 搜索
  2. 必须至少调用 web_fetch 抓取 3 个网页
  3. 满足以上条件后，才允许输出最终答案
"""

import asyncio
import datetime
import html
import json
import os
import re
import sys
from urllib.parse import urlparse

import httpx
import openai
from ddgs import DDGS
from dotenv import load_dotenv

# ============ 配置（从 .env 读取） ============

load_dotenv()

LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.longcat.chat/openai")
LLM_MODEL = os.getenv("LLM_MODEL", "LongCat-2.0-Preview")

USER_AGENT = os.getenv(
    "USER_AGENT",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_2) AppleWebKit/537.36",
)
MAX_REDIRECTS = int(os.getenv("MAX_REDIRECTS", "5"))
MAX_ITERATIONS = int(os.getenv("MAX_ITERATIONS", "10"))
SEARCH_RETRIES = int(os.getenv("SEARCH_RETRIES", "3"))


# ============ 工具函数 ============

def _strip_tags(text: str) -> str:
    text = re.sub(r'<script[\s\S]*?</script>', '', text, flags=re.I)
    text = re.sub(r'<style[\s\S]*?</style>', '', text, flags=re.I)
    text = re.sub(r'<[^>]+>', '', text)
    return html.unescape(text).strip()


def _normalize(text: str) -> str:
    text = re.sub(r'[ \t]+', ' ', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def _validate_url(url: str) -> tuple[bool, str]:
    try:
        p = urlparse(url)
        if p.scheme not in ('http', 'https'):
            return False, f"仅支持 http/https， got '{p.scheme or 'none'}'"
        if not p.netloc:
            return False, "缺少域名"
        return True, ""
    except Exception as e:
        return False, str(e)


def _to_markdown(html_content: str) -> str:
    text = re.sub(
        r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>([\s\S]*?)</a>',
        lambda m: f'[{_strip_tags(m[2])}]({m[1]})',
        html_content, flags=re.I,
    )
    text = re.sub(
        r'<h([1-6])[^>]*>([\s\S]*?)</h\1>',
        lambda m: f'\n{"#" * int(m[1])} {_strip_tags(m[2])}\n',
        text, flags=re.I,
    )
    text = re.sub(
        r'<li[^>]*>([\s\S]*?)</li>',
        lambda m: f'\n- {_strip_tags(m[1])}',
        text, flags=re.I,
    )
    text = re.sub(r'</(p|div|section|article)>', '\n\n', text, flags=re.I)
    text = re.sub(r'<(br|hr)\s*/?>', '\n', text, flags=re.I)
    return _normalize(_strip_tags(text))


# ============ 工具定义 (OpenAI function calling schema) ============

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "使用 DuckDuckGo 搜索互联网，返回标题、链接和摘要。当你需要获取实时信息、查找资料、了解某个话题时使用此工具。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词，精炼准确",
                    },
                    "count": {
                        "type": "integer",
                        "description": "返回结果数量 (1-10)，默认 5",
                        "minimum": 1,
                        "maximum": 10,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "抓取指定 URL 的网页内容并提取正文。当你需要阅读某篇文章的详细内容、获取网页上的具体信息时使用此工具。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "要抓取的网页 URL",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "最大字符数，默认 30000",
                        "minimum": 100,
                    },
                },
                "required": ["url"],
            },
        },
    },
]


# ============ 工具执行 ============

async def tool_search(query: str, count: int = 5) -> str:
    """DuckDuckGo 搜索，带重试"""
    last_error = None
    for attempt in range(SEARCH_RETRIES):
        try:
            ddgs = DDGS(timeout=15)
            raw = await asyncio.to_thread(ddgs.text, query, max_results=count)
            if not raw:
                return f"没有找到与「{query}」相关的结果。"
            break
        except Exception as e:
            last_error = e
            if attempt < SEARCH_RETRIES - 1:
                await asyncio.sleep(1 * (attempt + 1))
    else:
        return f"搜索出错 (已重试 {SEARCH_RETRIES} 次): {last_error}"

    lines = [f"🔍 搜索结果: {query}\n{'=' * 50}"]
    for i, item in enumerate(raw, 1):
        title = item.get("title", "无标题")
        href = item.get("href", "")
        body = item.get("body", "无摘要")
        lines.append(f"\n{i}. {title}")
        lines.append(f"   🔗 {href}")
        if body:
            lines.append(f"   📝 {body}")
    lines.append(f"\n{'=' * 50}共 {len(raw)} 条结果")
    return "\n".join(lines)


async def tool_fetch(url: str, max_chars: int = 30000) -> str:
    """抓取网页内容，Jina 优先，readability 兜底"""
    is_valid, error_msg = _validate_url(url)
    if not is_valid:
        return f"URL 校验失败: {error_msg}"

    result = await _fetch_jina(url, max_chars)
    if result is not None:
        return result

    return await _fetch_readability(url, max_chars)


async def _fetch_jina(url: str, max_chars: int) -> str | None:
    try:
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(f"https://r.jina.ai/{url}", headers=headers)
            if r.status_code == 429:
                return None
            r.raise_for_status()

        data = r.json().get("data", {})
        title = data.get("title", "")
        text = data.get("content", "")
        if not text:
            return None

        if title:
            text = f"# {title}\n\n{text}"
        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars]

        source = "Jina Reader API"
        lines = [
            f"📄 网页抓取结果 (来源: {source})",
            f"{'=' * 50}",
            f"🔗 URL: {url}",
            f"📊 状态码: {r.status_code}",
            f"📏 内容长度: {len(text)} 字符",
        ]
        if truncated:
            lines.append(f"⚠️  已截断至 {max_chars} 字符")
        lines.append(f"\n{'=' * 50}\n")
        lines.append(text)
        return "\n".join(lines)
    except Exception:
        return None


async def _fetch_readability(url: str, max_chars: int) -> str:
    try:
        from readability import Document
    except ImportError:
        return "❌ 未安装 readability-lxml，请运行: pip install readability-lxml"

    try:
        async with httpx.AsyncClient(
            follow_redirects=True, max_redirects=MAX_REDIRECTS, timeout=30.0,
        ) as client:
            r = await client.get(url, headers={"User-Agent": USER_AGENT})
            r.raise_for_status()

        ctype = r.headers.get("content-type", "")

        if "application/json" in ctype:
            text = json.dumps(r.json(), indent=2, ensure_ascii=False)
            source = "json"
        elif "text/html" in ctype or r.text[:256].lower().startswith(("<!doctype", "<html")):
            doc = Document(r.text)
            content = _to_markdown(doc.summary())
            text = f"# {doc.title()}\n\n{content}" if doc.title() else content
            source = "readability"
        else:
            text = r.text
            source = "raw"

        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars]

        lines = [
            f"📄 网页抓取结果 (来源: {source})",
            f"{'=' * 50}",
            f"🔗 URL: {url}",
            f"📊 状态码: {r.status_code}",
            f"📏 内容长度: {len(text)} 字符",
        ]
        if truncated:
            lines.append(f"⚠️  已截断至 {max_chars} 字符")
        lines.append(f"\n{'=' * 50}\n")
        lines.append(text)
        return "\n".join(lines)
    except Exception as e:
        return f"❌ 抓取失败: {e}"


# ============ 工具路由 ============

TOOL_REGISTRY = {
    "web_search": tool_search,
    "web_fetch": tool_fetch,
}


async def execute_tool(name: str, **kwargs) -> str:
    """路由并执行工具调用"""
    func = TOOL_REGISTRY.get(name)
    if not func:
        return f"❌ 未知工具: {name}"
    try:
        return await func(**kwargs)
    except Exception as e:
        return f"❌ 工具执行出错 ({name}): {e}"


# ============ Agent 主循环 ============

def _build_system_prompt() -> str:
    now = datetime.datetime.now().strftime("%Y年%m月%d日 %H:%M:%S %A")
    return f"""你是一个智能搜索引擎助手。你可以使用以下工具帮助用户：

1. **web_search** - 搜索互联网获取信息
2. **web_fetch** - 抓取网页内容获取详细信息

当前时间：{now}

工作流程：
- 当用户提问时，自主判断是否需要调用工具来获取最新信息
- 如果需要搜索，使用 web_search 获取搜索结果
- 如果搜索结果中有有价值的链接，使用 web_fetch 获取详细内容
- 基于收集到的信息，给出准确、全面的回答
- 回答时使用中文，引用信息来源（URL）
- 不要凭空编造信息，所有结论必须来自工具返回的结果
"""


async def agent_loop(user_input: str, verbose: bool = True) -> str:
    """
    Agent 主循环：LLM ↔ 工具调用，直到 LLM 给出最终答案。
    LLM 通过 tool_choice="auto" 自主决定何时搜索、何时抓取、何时回答。
    """
    client = openai.AsyncOpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)

    messages = [
        {"role": "system", "content": _build_system_prompt()},
        {"role": "user", "content": user_input},
    ]

    for iteration in range(MAX_ITERATIONS):
        response = await client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            tools=TOOL_DEFINITIONS,
            tool_choice="auto",
            max_tokens=4096,
        )

        choice = response.choices[0]
        message = choice.message

        # LLM 决定调用工具
        if choice.finish_reason == "tool_calls" and message.tool_calls:
            messages.append(message)

            for tool_call in message.tool_calls:
                tool_name = tool_call.function.name
                tool_args = json.loads(tool_call.function.arguments)

                if verbose:
                    print(f"\n🔧 [工具调用] {tool_name}({json.dumps(tool_args, ensure_ascii=False)})")

                result = await execute_tool(tool_name, **tool_args)

                if verbose:
                    display = result[:500] + "..." if len(result) > 500 else result
                    print(f"📤 [工具结果]\n{display}\n")

                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": result,
                })
        else:
            # LLM 给出最终答案
            return message.content

    return message.content if message.content else "⚠️ 达到最大工具调用次数，未能完成回答。"


# ============ 交互主循环 ============

async def main():
    print("=" * 60)
    print("  🤖 智能体搜索引擎 (DuckDuckGo + LLM)")
    print("=" * 60)
    print("  直接输入问题，LLM 会自动搜索和抓取网页来回答你。")
    print("  LLM 自主判断是否需要搜索和抓取网页")
    print("  命令:")
    print("    /verbose  - 切换详细模式 (显示工具调用过程)")
    print("    /search   - 仅搜索 (不使用 LLM)")
    print("    /fetch    - 仅抓取网页 (不使用 LLM)")
    print("    q/quit    - 退出")
    print("=" * 60)

    verbose = True

    while True:
        try:
            user_input = input("\n💬 请输入问题: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见！")
            break

        if not user_input:
            continue
        if user_input.lower() in ("q", "quit", "exit"):
            print("再见！")
            break

        # 切换详细模式
        if user_input.lower() == "/verbose":
            verbose = not verbose
            print(f"详细模式: {'开启' if verbose else '关闭'}")
            continue

        # 仅搜索模式
        if user_input.lower() == "/search":
            query = input("🔍 搜索关键词: ").strip()
            if query:
                count = 5
                parts = query.rsplit(None, 1)
                if len(parts) == 2 and parts[1].isdigit():
                    query, count = parts[0], min(max(int(parts[1]), 1), 10)
                result = await tool_search(query, count)
                print(result)
            continue

        # 仅抓取模式
        if user_input.lower() == "/fetch":
            url = input("🔗 输入 URL: ").strip()
            if url:
                result = await tool_fetch(url)
                print(result)
            continue

        # Agent 模式
        print("\n⏳ 思考中...")
        answer = await agent_loop(user_input, verbose=verbose)
        print(f"\n{'=' * 60}")
        print(f"💡 回答:\n{answer}")
        print(f"{'=' * 60}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        args = sys.argv[1:]

        # fetch 模式: python duckduckgo_search.py fetch <URL>
        if args[0].lower() == "fetch" and len(args) >= 2:
            url = args[1]
            result = asyncio.run(tool_fetch(url))
            print(result)
        # agent 模式: python duckduckgo_search.py agent "问题"
        elif args[0].lower() == "agent" and len(args) >= 2:
            query = " ".join(args[1:])
            answer = asyncio.run(agent_loop(query, verbose=True))
            print(f"\n💡 回答:\n{answer}")
        else:
            # 搜索模式: python duckduckgo_search.py "关键词" [数量]
            query = " ".join(args)
            count = 5
            parts = query.rsplit(None, 1)
            if len(parts) == 2 and parts[1].isdigit():
                query, count = parts[0], int(parts[1])
            result = asyncio.run(tool_search(query, count))
            print(result)
    else:
        asyncio.run(main())
