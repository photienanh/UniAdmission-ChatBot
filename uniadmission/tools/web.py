"""Các tool tìm trên web: Brave Search xếp hạng lại bằng embedding, và đọc nội dung trang."""

import asyncio
import logging
import time
from typing import Literal
from urllib.parse import urlparse

import httpx
import trafilatura
from pydantic import Field

from uniadmission.core.config import settings
from uniadmission.core.net import GuardedTransport
from uniadmission.database.repositories import universities as repo
from uniadmission.llm import embeddings
from uniadmission.tools.base import RunContext, Tool, ToolError
from uniadmission.tools.excerpt import excerpt, rows_that_fit
from uniadmission.tools.schools import find_schools

logger = logging.getLogger(__name__)

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
OFFICIAL_SUFFIXES = (".edu.vn", ".gov.vn")
MAX_PAGE_CHARS = 12_000  # Phần đưa cho agent
MAX_FETCHED_CHARS = 100_000
MAX_PAGE_BYTES = 5_000_000
MAX_REDIRECTS = 5
PAGE_SECONDS = 15
MAX_RESULTS = 8
BRAVE_INTERVAL = 1.05
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Safari/537.36"}

# Gói miễn phí của Brave giới hạn 1 request/giây cho cả ứng dụng
_brave_lock = asyncio.Lock()
_brave_last_call = 0.0


class search_web(Tool):
    """Tìm trên web. Trả về danh sách trang gồm tiêu đề, URL và mô tả ngắn; dùng read_page để đọc nội dung."""

    query: str = Field(min_length=1, description="Từ khoá ngắn gọn, nhắm tới trang chứa thông tin gốc")
    prefer_official: bool = Field(False, description=(
        "Ưu tiên trang chính thức .edu.vn, .gov.vn; nên bật khi cần số liệu, quy chế, thông báo của trường"))
    published_within: Literal["any", "month", "year"] = Field("any", description="Chỉ lấy trang đăng gần đây")

    @property
    def label(self) -> str:
        return f"Tìm web “{self.query}”"

    async def run(self, ctx: RunContext) -> str:
        try:
            async with httpx.AsyncClient(timeout=10, headers=_HEADERS) as client:
                found = await _brave_search(client, self.query, self.published_within)
        except httpx.HTTPError as exc:
            logger.warning("Brave Search lỗi: %r", exc)
            raise ToolError("Không tìm được trên web lúc này.")
        results = (await _rank(found, self.query, self.prefer_official))[:MAX_RESULTS]
        if not results:
            return "Không có kết quả, hãy thử từ khoá khác."
        ctx.web_results.update({r["url"]: r for r in results})
        return "\n\n".join(rows_that_fit(
            [f"{r['title']}\n{r['url']}\n{r.get('description') or ''}" for r in results], self._max_chars, "\n\n"))


class read_page(Tool):
    """Đọc nội dung một trang có trong kết quả của search_web."""

    url: str = Field(description="URL lấy nguyên văn từ kết quả của search_web")

    @property
    def label(self) -> str:
        return f"Đọc {urlparse(self.url).hostname or 'trang web'}"

    async def run(self, ctx: RunContext) -> str:
        # Chỉ đọc trang do máy tìm kiếm trả về: model không được tự chọn địa chỉ, ví dụ mạng nội bộ
        result = ctx.web_results.get(self.url)
        if result is None:
            raise ToolError("Chỉ đọc được URL có trong kết quả của search_web.")
        if ctx.pages_left <= 0:
            raise ToolError("Đã hết số trang được đọc, hãy trả lời bằng thông tin đã có.")
        ctx.pages_left -= 1
        try:
            text = await _fetch_text(self.url)
        except Exception as exc:
            logger.info("Không đọc được %s: %r", self.url, exc)
            text = ""
        if not text:
            ctx.pages_left += 1
            raise ToolError("Không đọc được trang này, hãy chọn trang khác.")
        text = excerpt(text, min(MAX_PAGE_CHARS, self._max_chars), ctx.question)
        ctx.add_sources([{
            "url": self.url, "title": result["title"], "description": result.get("description") or "", "text": text}])
        return text


WEB_TOOLS: tuple[type[Tool], ...] = (search_web, read_page)


async def _brave_search(client: httpx.AsyncClient, query: str, published_within: str) -> list[dict]:
    params = {"q": query, "count": 20, "search_lang": "vi", "safesearch": "moderate", "text_decorations": "false"}
    if published_within != "any":
        params["freshness"] = {"month": "pm", "year": "py"}[published_within]

    global _brave_last_call
    for _ in range(2):  # Đồng hồ hai bên lệch nhau nên đôi khi vẫn bị từ chối, thử lại một lần
        async with _brave_lock:
            await asyncio.sleep(max(0, _brave_last_call + BRAVE_INTERVAL - time.monotonic()))
            response = await client.get(
                BRAVE_URL,
                headers={"X-Subscription-Token": settings.brave_api_key, "Accept": "application/json"},
                params=params,
            )
            _brave_last_call = time.monotonic()
        if response.status_code != 429:
            break
    response.raise_for_status()
    results = response.json().get("web", {}).get("results", [])
    return [r for r in results if r.get("url") and r.get("title")]


async def _rank(results: list[dict], query: str, official_first: bool) -> list[dict]:
    """Sắp theo độ gần nghĩa, cộng điểm cho đúng trường và trang chính thức."""
    if not results:
        return []
    texts = [f"{r['title']}. {r.get('description') or ''}" for r in results]
    query_vector = (await embeddings.embed_queries([query]))[0]
    vectors = await embeddings.embed_passages(texts)
    schools = await repo.list_universities()
    wanted = {s.id for s in find_schools(query, schools)}

    def score(index: int) -> float:
        total = sum(a * b for a, b in zip(query_vector, vectors[index]))
        if wanted:
            mentioned = {s.id for s in find_schools(f"{texts[index]} {results[index]['url']}", schools)}
            if mentioned & wanted:
                total += 0.5
            elif mentioned:
                total -= 0.5
        if official_first and _is_official(results[index]["url"]):
            total += 0.5
        return total

    return [results[i] for i in sorted(range(len(results)), key=score, reverse=True)]


def _is_official(url: str) -> bool:
    return (urlparse(url).hostname or "").endswith(OFFICIAL_SUFFIXES)


async def _fetch_text(url: str) -> str:
    async with asyncio.timeout(PAGE_SECONDS):
        page = await _download(url)
    if not page:
        return ""
    text = await asyncio.to_thread(trafilatura.extract, page, url=url, include_tables=True, favor_recall=True)
    return (text or "")[:MAX_FETCHED_CHARS]


async def _download(url: str) -> bytes:
    """HTML của trang, cắt ở MAX_PAGE_BYTES. Trang tìm được có thể chuyển hướng tới bất cứ đâu, kể cả mạng nội bộ."""
    # Nhiều trang .edu.vn có chứng chỉ lỗi; ở đây chỉ đọc nội dung công khai nên bỏ qua kiểm tra
    async with httpx.AsyncClient(
        transport=GuardedTransport(verify=False), trust_env=False, timeout=10,
        # Các kiểu nén khác có thể bung một gói nhỏ thành hàng GB
        headers={**_HEADERS, "Accept-Encoding": "gzip"},
    ) as client:
        request = client.build_request("GET", url)
        # Tự theo chuyển hướng: httpx đọc hết nội dung của từng trang trung gian, không giới hạn được
        for _ in range(MAX_REDIRECTS + 1):
            response = await client.send(request, stream=True)
            try:
                if response.next_request is not None:
                    request = response.next_request
                    continue
                if "html" not in response.headers.get("content-type", ""):
                    return b""
                if response.headers.get("content-encoding", "identity").lower() not in ("identity", "gzip"):
                    return b""
                page = bytearray()
                async for part in response.aiter_bytes():
                    page += part
                    if len(page) >= MAX_PAGE_BYTES:
                        break
                return bytes(page[:MAX_PAGE_BYTES])
            finally:
                await response.aclose()
    return b""
