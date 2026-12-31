"""Luồng tìm web, dựng bằng LangGraph:

    plan ─► search ─► pick ─► read ─► write ─► END
              ▲                ▲        │
              │                └────────┤ thông tin chính nằm ở file PDF, ảnh trong trang
              └─────────────────────────┘ chưa thấy thông tin chính: tìm từ khoá khác

Chỉ được quay lại một lần. File không đọc được thì chuyển sang tìm từ khoá khác luôn, không hỏi lại LLM.

LLM chọn từ khoá (`plan`), chọn trang (`pick`) và viết báo cáo (`write`); tìm và đọc trang do code làm song song. Tách
khỏi agent điều phối để nội dung dài của các trang web không lẫn vào hội thoại với người dùng.
"""

import asyncio
import logging
import re
import time
from dataclasses import replace
from typing import Iterable, TypedDict
from urllib.parse import urlparse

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

logger = logging.getLogger(__name__)

NAME = "Tìm web"
MAX_ROUNDS = 2  # Số lần đọc: các trang được chọn, rồi file PDF đính kèm hoặc trang của từ khoá mới
MAX_SECONDS = 25
QUERIES, PAGES, MORE_PAGES = 3, 4, 2  # Số từ khoá, số trang đọc lần đầu, số trang hoặc file PDF đọc thêm
SERVER_QUERIES, SERVER_PAGES, SERVER_MORE_PAGES = 2, 3, 1  # Máy chủ của người dùng đọc chậm và context nhỏ
PAGE_CHARS = 6_000
AGAIN_QUERIES = 2
AGAIN_SECONDS = 8  # Còn ít thời gian hơn thì tìm lại cũng không kịp đọc
MAX_CHOICES = 16  # Số kết quả đưa cho LLM chọn
MAX_DESCRIPTION = 200
MAX_QUERY_WORDS = 16  # Từ khoá dài như một câu thì máy tìm kiếm trả về kết quả lạc đề
MAX_QUERY_CHARS = 200
SHORT_PARAMS = GenerationParams(temperature=0.2, max_tokens=200)
REPORT_PARAMS = GenerationParams(temperature=0.2, max_tokens=3072)
SERVER_REPORT_PARAMS = GenerationParams(temperature=0.2, max_tokens=2048)
CUT_REPORT = "\n\n(Báo cáo dài quá nên bị ngắt ở đây, phần sau không còn: đừng coi điều không được nhắc tới là không có.)"
MISSED = "(Tìm bị lỗi nên chưa có kết quả cho từ khoá: {queries}. Không được coi là đã tìm mà không thấy.)"
_READ = re.compile(r"^\W*ĐỌC\b(.+)$", re.M)
_SEARCH = re.compile(r"^\W*TÌM\s*\W*:\W*(.+)$", re.M)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


class State(TypedDict, total=False):
    task: str
    queries: list[str]
    missed: list[str]  # Từ khoá chưa tìm được vì máy tìm kiếm lỗi
    urls: list[str]  # Trang cần đọc, quan trọng nhất đứng đầu
    pages: dict[str, str]  # Nội dung đã đọc, theo URL
    failed: list[str]
    rounds: int
    fallback: list[str]  # Từ khoá để tìm khi file không đọc được
    next: str  # Bước sau `read`, `write`
    report: str


async def plan(state: State, runtime: Runtime[RunContext]) -> State:
    count = SERVER_QUERIES if _small(runtime.context) else QUERIES
    text, _ = await _ask("từ khoá", prompts.WEB_PLAN.format(task=state["task"], count=count), SHORT_PARAMS, runtime.context)
    queries = _queries(text.splitlines())[:count]
    return {"queries": queries or [state["task"][:MAX_QUERY_CHARS]]}


async def search(state: State, runtime: Runtime[RunContext]) -> State:
    # Chỉ từ khoá đầu ưu tiên trang chính thức: học phí, tin tức hay nằm ở báo
    found = await asyncio.gather(*(
        _search(search_web(query=q, prefer_official=i == 0), runtime.context) for i, q in enumerate(state["queries"])))
    missed = [q for q in state.get("missed", []) if q not in state["queries"]]
    missed += [q for q, results in zip(state["queries"], found) if results is None]
    found = [results or [] for results in found]
    # Xen kẽ kết quả của các từ khoá để ý nào cũng có trang
    longest = max(map(len, found), default=0)
    urls = [results[i]["url"] for i in range(longest) for results in found if i < len(results)]
    seen = {*state.get("pages", {}), *state.get("failed", [])}
    return {"urls": [url for url in dict.fromkeys(urls) if url not in seen][:MAX_CHOICES], "missed": missed}


async def pick(state: State, runtime: Runtime[RunContext]) -> State:
    """LLM chọn trang; các trang còn lại xếp sau để thay cho trang không đọc được."""
    ctx, urls = runtime.context, state["urls"]
    count = _pages(state, ctx)
    if len(urls) <= count or time.monotonic() > ctx.deadline:
        return {}
    results = "\n".join(
        f"{i}. {r['title']}\n   {r['url']}\n   {(r.get('description') or '')[:MAX_DESCRIPTION]}"
        for i, r in enumerate((ctx.web_results[url] for url in urls), 1))
    text, _ = await _ask("chọn trang", prompts.WEB_PICK.format(task=state["task"], results=results, count=count), SHORT_PARAMS, ctx)
    chosen = [urls[int(n) - 1] for n in re.findall(r"\b\d{1,2}\b", text) if 0 < int(n) <= len(urls)]
    return {"urls": list(dict.fromkeys([*chosen, *urls]))}


async def read(state: State, runtime: Runtime[RunContext]) -> State:
    """Đọc song song các trang đứng đầu `urls`; trang nào lỗi thì đọc trang kế tiếp thay vào."""
    ctx, pages, waiting = runtime.context, dict(state.get("pages", {})), list(state["urls"])
    failed, left = list(state.get("failed", [])), _pages(state, ctx)
    limit = _page_room(ctx)
    while left and waiting and time.monotonic() < ctx.deadline:
        # Trang cùng nơi với trang vừa đọc hỏng, mà chưa đọc được trang nào ở đó, thường cũng hỏng: để sau cùng chứ không bỏ
        broken = {_host(url) for url in failed} - {_host(url) for url in pages}
        waiting.sort(key=lambda url: _host(url) in broken)
        batch, waiting = waiting[:left], waiting[left:]
        for url, text in zip(batch, await asyncio.gather(*(_read(url, limit, ctx) for url in batch))):
            if text and text not in pages.values():  # Cùng một trang ở địa chỉ khác không thêm được gì
                pages[url] = text
                left -= 1
            else:
                failed.append(url)
    done: State = {"pages": pages, "failed": failed, "fallback": []}
    if len(pages) == len(state.get("pages", {})) and (queries := state.get("fallback")):
        return {**done, "next": "search", "queries": queries}
    return {**done, "next": "write", "rounds": state.get("rounds", 0) + 1}


async def write(state: State, runtime: Runtime[RunContext]) -> State:
    ctx, pages = runtime.context, state["pages"]
    found = ctx.web_results
    parts = [f"## {found[url]['title']}\n{found[url].get('source', url)}\n{text}" for url, text in pages.items()]
    if not pages:  # Không đọc được trang nào thì phần mô tả vẫn có ích
        parts = [f"- {r['title']}: {r['url']}\n  {r.get('description') or ''}" for r in found.values()]
    missed = state.get("missed", [])
    # Bảng số liệu hay nằm ở file đính kèm, ảnh chụp của trang thông báo, hoặc ở phần bị lược của trang dài
    files = {url for url in ctx.web_results if url not in pages and url not in state["failed"] and any(url in text for text in pages.values())}
    left = ctx.deadline - time.monotonic() if state["rounds"] < MAX_ROUNDS else 0
    actions = [prompts.WEB_READ_ACTION] if files and left > 0 else []
    if left > AGAIN_SECONDS:
        actions.append(prompts.WEB_SEARCH_ACTION.format(queries="; ".join(state["queries"])))
    ask = prompts.WEB_REPORT_ASK
    if actions:
        ask = prompts.WEB_MORE_ASK.format(count=AGAIN_QUERIES, actions="\n".join(actions)) + ask
    evidence = "\n\n".join(parts) or "(Không tìm được trang nào)"
    note = "\n\n" + MISSED.format(queries="; ".join(missed)) if missed else ""
    evidence += note
    params = SERVER_REPORT_PARAMS if _small(ctx) else REPORT_PARAMS
    text, truncated = await _ask("báo cáo", prompts.WEB_REPORT.format(task=state["task"], evidence=evidence, ask=ask), params, ctx)
    if actions:
        # Chỉ nhận URL có trong trang đã đọc: model không được tự chọn địa chỉ. Tìm URL trong cả dòng vì LLM hay kèm tên file
        wanted = [[url for url in files if url in line] for line in _READ.findall(text)]
        urls = list(dict.fromkeys(max(found, key=len) for found in wanted if found))
        queries = [q for q in _queries(_SEARCH.findall(text)) if q not in state["queries"] or q in missed][:AGAIN_QUERIES] if left > AGAIN_SECONDS else []
        if urls:
            return {"next": "read", "urls": urls, "fallback": queries}
        if queries:
            return {"next": "search", "queries": queries}
        if _READ.search(text) or _SEARCH.search(text):  # Đòi việc không làm được: bắt viết báo cáo
            logger.info("Yêu cầu không dùng được của luồng tìm web: %s", text[:500])
            return {"next": "write", "rounds": MAX_ROUNDS}
    return {"next": END, "report": text + (CUT_REPORT if truncated else "") + note}


def _build():
    graph = StateGraph(State, context_schema=RunContext)
    for node in (plan, search, pick, read, write):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "search")
    graph.add_edge("search", "pick")
    graph.add_edge("pick", "read")
    graph.add_conditional_edges("read", lambda state: state["next"], ["search", "write"])
    graph.add_conditional_edges("write", lambda state: state["next"], ["read", "search", "write", END])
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
        own = replace(ctx, question=self.task, web_results={}, pages_left=PAGES + MORE_PAGES,
                      deadline=time.monotonic() + MAX_SECONDS * (ctx.provider.patience if ctx.provider else 1))
        return (await GRAPH.ainvoke({"task": self.task}, context=own))["report"]


def _queries(lines: Iterable[str]) -> list[str]:
    """Từ khoá sạch từ các dòng LLM viết: có dòng gộp nhiều từ khoá hoặc kèm lời giải thích trong ngoặc."""
    found = []
    for line in lines:
        for query in re.sub(r"\([^()]*\)?", " ", _BULLET.sub("", line)).split(";"):
            query = " ".join(re.sub("[“”]", '"', query).strip(" *`").split()[:MAX_QUERY_WORDS])[:MAX_QUERY_CHARS]
            # Giữ cặp ngoặc kép quanh một cụm từ (tìm đúng cụm đó); bỏ ngoặc bao cả dòng hoặc ngoặc lẻ
            if query.count('"') % 2:
                query = query.replace('"', "")
            elif query.count('"') == 2:
                query = re.sub(r'^"([^"]*)"$', r"\1", query)
            found.append(query.strip())
    return list(dict.fromkeys(filter(None, found)))


def _host(url: str) -> str:
    return urlparse(url).hostname or ""


async def _ask(part: str, request: str, params: GenerationParams, ctx: RunContext) -> tuple[str, bool]:
    """Câu trả lời, và nó có bị cụt không. `part`: tên bước trong thống kê token."""
    return await ask_once(f"{NAME}: {part}", [SystemMessage(prompts.web_researcher()), HumanMessage(request)], params, ctx)


async def _search(tool: search_web, ctx: RunContext) -> list[dict] | None:
    """None nếu máy tìm kiếm lỗi, khác với tìm được nhưng không có kết quả."""
    step, ok = ctx.start_step(NAME, tool.label), False
    try:
        found = await tool.find(ctx)
        ok = True
        return found
    except ToolError:
        return None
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


def _pages(state: State, ctx: RunContext) -> int:
    """Số trang được đọc ở vòng này."""
    first, more = (SERVER_PAGES, SERVER_MORE_PAGES) if _small(ctx) else (PAGES, MORE_PAGES)
    return more if state.get("rounds") else first


def _page_room(ctx: RunContext) -> int:
    """Số ký tự cho mỗi trang, để mọi trang của cả hai vòng vẫn vừa context của model nhỏ."""
    context = ctx.provider.context if ctx.provider else None
    if not context:
        return PAGE_CHARS
    # Trừ câu trả lời, prompt, tiêu đề và URL của các trang
    room = (context - SERVER_REPORT_PARAMS.max_tokens - MARGIN) * CHARS_PER_TOKEN - 5_000
    return max(400, min(PAGE_CHARS, int(room / (SERVER_PAGES + SERVER_MORE_PAGES))))
