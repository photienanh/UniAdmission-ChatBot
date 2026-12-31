"""Luồng tìm web, dựng bằng LangGraph:

    plan ─► search ─► pick ─► read ─► write ─► END
                               ▲        │
                               └────────┘ cần đọc file PDF đính kèm (một lần)

LLM chọn từ khoá (`plan`), chọn trang (`pick`) và viết báo cáo (`write`); tìm và đọc trang do code làm song song. Tách
khỏi agent điều phối để nội dung dài của các trang web không lẫn vào hội thoại với người dùng.
"""

import asyncio
import re
import time
from dataclasses import replace
from typing import TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from pydantic import Field

from uniadmission.agents import prompts
from uniadmission.agents.base import CHARS_PER_TOKEN, MARGIN, ask_once
from uniadmission.core.types import GenerationParams
from uniadmission.llm.providers import ServerProvider
from uniadmission.tools.base import RunContext, Tool, ToolError
from uniadmission.tools.web import read_page, search_web

NAME = "Tìm web"
MAX_ROUNDS = 2  # Số lần đọc: các trang được chọn, rồi file PDF đính kèm
MAX_SECONDS = 25
QUERIES, PAGES, FILES = 3, 4, 2  # Số từ khoá, số trang đọc lần đầu, số file PDF đọc thêm
SERVER_QUERIES, SERVER_PAGES, SERVER_FILES = 2, 3, 1  # Máy chủ của người dùng đọc chậm và context nhỏ
PAGE_CHARS = 6_000
MAX_CHOICES = 16  # Số kết quả đưa cho LLM chọn
MAX_DESCRIPTION = 200
MAX_QUERY_CHARS = 200
SHORT_PARAMS = GenerationParams(temperature=0.2, max_tokens=200)
REPORT_PARAMS = GenerationParams(temperature=0.2, max_tokens=2048)
_READ = re.compile(r"^\W*ĐỌC\s*:\W*(https?://[^\s<>`*]+)", re.M)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


class State(TypedDict, total=False):
    task: str
    queries: list[str]
    urls: list[str]  # Trang cần đọc, quan trọng nhất đứng đầu
    pages: dict[str, str]  # Nội dung đã đọc, theo URL
    rounds: int
    report: str


async def plan(state: State, runtime: Runtime[RunContext]) -> State:
    count = SERVER_QUERIES if _small(runtime.context) else QUERIES
    text = await _ask("từ khoá", prompts.WEB_PLAN.format(task=state["task"], count=count), SHORT_PARAMS, runtime.context)
    lines = [_BULLET.sub("", line).strip(' "“”*`') for line in text.splitlines()]
    queries = list(dict.fromkeys(line[:MAX_QUERY_CHARS] for line in lines if line))[:count]
    return {"queries": queries or [state["task"][:MAX_QUERY_CHARS]]}


async def search(state: State, runtime: Runtime[RunContext]) -> State:
    # Chỉ từ khoá đầu ưu tiên trang chính thức: học phí, tin tức hay nằm ở báo
    found = await asyncio.gather(*(
        _search(search_web(query=q, prefer_official=i == 0), runtime.context) for i, q in enumerate(state["queries"])))
    # Xen kẽ kết quả của các từ khoá để ý nào cũng có trang
    longest = max(map(len, found), default=0)
    urls = [results[i]["url"] for i in range(longest) for results in found if i < len(results)]
    return {"urls": list(dict.fromkeys(urls))[:MAX_CHOICES]}


async def pick(state: State, runtime: Runtime[RunContext]) -> State:
    """LLM chọn trang; các trang còn lại xếp sau để thay cho trang không đọc được."""
    ctx, urls = runtime.context, state["urls"]
    count = _pages(ctx)
    if len(urls) <= count or time.monotonic() > ctx.deadline:
        return {}
    results = "\n".join(
        f"{i}. {r['title']}\n   {r['url']}\n   {(r.get('description') or '')[:MAX_DESCRIPTION]}"
        for i, r in enumerate((ctx.web_results[url] for url in urls), 1))
    text = await _ask("chọn trang", prompts.WEB_PICK.format(task=state["task"], results=results, count=count), SHORT_PARAMS, ctx)
    chosen = [urls[int(n) - 1] for n in re.findall(r"\b\d{1,2}\b", text) if 0 < int(n) <= len(urls)]
    return {"urls": list(dict.fromkeys([*chosen, *urls]))}


async def read(state: State, runtime: Runtime[RunContext]) -> State:
    """Đọc song song các trang đứng đầu `urls`; trang nào lỗi thì đọc trang kế tiếp thay vào."""
    ctx, pages, waiting = runtime.context, dict(state.get("pages", {})), list(state["urls"])
    left = _files(ctx) if state.get("rounds") else _pages(ctx)
    limit = _page_room(ctx)
    while left and waiting and time.monotonic() < ctx.deadline:
        batch, waiting = waiting[:left], waiting[left:]
        for url, text in zip(batch, await asyncio.gather(*(_read(url, limit, ctx) for url in batch))):
            if text:
                pages[url] = text
                left -= 1
    return {"pages": pages, "rounds": state.get("rounds", 0) + 1}


async def write(state: State, runtime: Runtime[RunContext]) -> State:
    ctx, pages = runtime.context, state["pages"]
    parts = [f"## {ctx.web_results[url]['title']}\n{url}\n{text}" for url, text in pages.items()]
    if not pages:  # Không đọc được trang nào thì phần mô tả vẫn có ích
        parts = [f"- {r['title']}: {r['url']}\n  {r.get('description') or ''}" for r in ctx.web_results.values()]
    # Bảng số liệu hay nằm ở file đính kèm của trang thông báo, nên được đọc thêm một lần
    files = {url for url in ctx.web_results if url not in pages and any(url in text for text in pages.values())}
    may_read = files and state["rounds"] < MAX_ROUNDS and time.monotonic() < ctx.deadline
    ask = (prompts.WEB_FILE_ASK.format(count=_files(ctx)) if may_read else "") + prompts.WEB_REPORT_ASK
    evidence = "\n\n".join(parts) or "(Không tìm được trang nào)"
    text = await _ask("báo cáo", prompts.WEB_REPORT.format(task=state["task"], evidence=evidence, ask=ask), REPORT_PARAMS, ctx)
    # Chỉ nhận URL có trong trang đã đọc: model không được tự chọn địa chỉ
    if may_read and (urls := [url for url in _READ.findall(text) if url in files]):
        return {"urls": list(dict.fromkeys(urls))}
    return {"report": text}


def _build():
    graph = StateGraph(State, context_schema=RunContext)
    for node in (plan, search, pick, read, write):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "search")
    graph.add_edge("search", "pick")
    graph.add_edge("pick", "read")
    graph.add_edge("read", "write")
    graph.add_conditional_edges("write", lambda state: "report" in state, {True: END, False: "read"})
    return graph.compile()


GRAPH = _build()


class research_web(Tool):
    """Giao cho agent tìm web một nhiệm vụ và nhận lại báo cáo kèm URL."""

    task: str = Field(min_length=1, description="Thông tin cần tìm, đủ tên trường, ngành, năm")

    @property
    def label(self) -> str:
        return "Tìm thêm thông tin trên mạng"

    async def run(self, ctx: RunContext) -> str:
        if ctx.web_tasks_left <= 0:
            raise ToolError("Đã hết số nhiệm vụ tìm web, hãy trả lời bằng thông tin đã có.")
        ctx.web_tasks_left -= 1
        # Dùng chung nguồn và tiến độ với agent điều phối, riêng kết quả tìm kiếm và số trang được đọc
        own = replace(ctx, question=self.task, web_results={}, pages_left=PAGES + FILES,
                      deadline=time.monotonic() + MAX_SECONDS * (ctx.provider.patience if ctx.provider else 1))
        return (await GRAPH.ainvoke({"task": self.task}, context=own))["report"]


async def _ask(part: str, request: str, params: GenerationParams, ctx: RunContext) -> str:
    """`part`: tên bước trong thống kê token."""
    return await ask_once(f"{NAME}: {part}", [SystemMessage(prompts.web_researcher()), HumanMessage(request)], params, ctx)


async def _search(tool: search_web, ctx: RunContext) -> list[dict]:
    step, ok = ctx.start_step(NAME, tool.label), False
    try:
        found = await tool.find(ctx)
        ok = True
        return found
    except ToolError:
        return []
    finally:
        ctx.finish_step(step, ok)


async def _read(url: str, limit: int, ctx: RunContext) -> str:
    tool = read_page(url=url)
    tool._max_chars = limit
    step, ok = ctx.start_step(NAME, tool.label), False
    try:
        text = await tool.run(ctx)
        ok = True
        return text
    except ToolError:
        return ""
    finally:
        ctx.finish_step(step, ok)


def _small(ctx: RunContext) -> bool:
    return isinstance(ctx.provider, ServerProvider)


def _pages(ctx: RunContext) -> int:
    return SERVER_PAGES if _small(ctx) else PAGES


def _files(ctx: RunContext) -> int:
    return SERVER_FILES if _small(ctx) else FILES


def _page_room(ctx: RunContext) -> int:
    """Số ký tự cho mỗi trang, để mọi trang và file vẫn vừa context của model nhỏ."""
    context = ctx.provider.context if ctx.provider else None
    if not context:
        return PAGE_CHARS
    # Trừ câu trả lời, prompt, tiêu đề và URL của các trang
    room = (context - REPORT_PARAMS.max_tokens - MARGIN) * CHARS_PER_TOKEN - 5_000
    return max(400, min(PAGE_CHARS, int(room / (_pages(ctx) + _files(ctx)))))
