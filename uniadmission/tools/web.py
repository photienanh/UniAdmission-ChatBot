"""Các tool tìm trên web: Brave Search xếp hạng lại bằng embedding, và đọc nội dung trang, file PDF."""

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import unquote, urldefrag, urljoin, urlparse

import httpx
import trafilatura
from lxml import etree, html
from trafilatura.utils import decode_file
from pydantic import Field

from uniadmission.core.config import settings
from uniadmission.core.net import GuardedTransport
from uniadmission.database.repositories import universities as repo
from uniadmission.llm import embeddings, ocr
from uniadmission.rag.text import search_key
from uniadmission.tools import pdf
from uniadmission.tools.base import RunContext, Tool, ToolError
from uniadmission.tools.cache import TTLCache
from uniadmission.tools.excerpt import excerpt, rows_that_fit
from uniadmission.tools.schools import find_schools

logger = logging.getLogger(__name__)

BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
OFFICIAL_SUFFIXES = (".edu.vn", ".gov.vn")
MAX_PAGE_CHARS = 12_000  # Phần đưa cho agent
MAX_FETCHED_CHARS = 100_000
MAX_PAGE_BYTES = 5_000_000
MAX_PDF_BYTES = 15_000_000
SCAN_READER = "Đọc PDF scan"  # Tên trong thống kê token
MAX_FILES = 10  # Số file PDF được nêu ở mỗi trang
MAX_REDIRECTS = 5
PAGE_SECONDS = 15
MAX_RESULTS = 8
BRAVE_INTERVAL = 1.05
CACHE_SECONDS = 3 * 3600  # Hỏi lại chuyện vừa tra thì không tải lại; ngắn để thông báo mới vẫn được thấy trong ngày
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Safari/537.36"}

# Gói miễn phí của Brave giới hạn 1 request/giây cho cả ứng dụng
_brave_lock = asyncio.Lock()
_brave_last_call = 0.0

# Dùng chung cho mọi người dùng vì chỉ chứa nội dung công khai. Chỉ lưu lần thành công
_found: TTLCache[list[dict]] = TTLCache(CACHE_SECONDS, 500)
_pages: TTLCache["Page"] = TTLCache(CACHE_SECONDS, 200)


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
        results = await self.find(ctx)
        if not results:
            return "Không có kết quả, hãy thử từ khoá khác."
        return "\n\n".join(rows_that_fit(
            [f"{r['title']}\n{r['url']}\n{r.get('description') or ''}" for r in results], self._max_chars, "\n\n"))

    async def find(self, ctx: RunContext) -> list[dict]:
        """Các kết quả, hợp nhất đứng đầu; từ đây `read_page` được đọc chúng."""
        key = (" ".join(self.query.lower().split()), self.published_within)
        found = _found.get(key)
        if found is None:
            try:
                async with httpx.AsyncClient(timeout=10, headers=_HEADERS) as client:
                    found = await _brave_search(client, self.query, self.published_within)
            except httpx.HTTPError as exc:
                logger.warning("Brave Search lỗi: %r", exc)
                raise ToolError("Không tìm được trên web lúc này.")
            if found:
                _found.put(key, found)
        results = (await _rank(found, self.query, self.prefer_official))[:MAX_RESULTS]
        ctx.web_results.update({r["url"]: r for r in results})
        return results


class read_page(Tool):
    """Đọc nội dung một trang web hoặc file PDF có trong kết quả của search_web, hoặc file PDF nêu ở cuối trang đã đọc."""

    url: str = Field(description="URL lấy nguyên văn từ kết quả của search_web hoặc từ danh sách file PDF của trang đã đọc")

    @property
    def label(self) -> str:
        return f"Đọc {urlparse(self.url).hostname or 'trang web'}"

    async def run(self, ctx: RunContext) -> str:
        # Chỉ đọc trang do máy tìm kiếm trả về và file có link trong đó: model không được tự chọn địa chỉ, ví dụ mạng nội bộ
        result = ctx.web_results.get(self.url)
        if result is None:
            raise ToolError("Chỉ đọc được URL có trong kết quả của search_web hoặc danh sách file PDF của trang đã đọc.")
        if ctx.pages_left <= 0:
            raise ToolError("Đã hết số trang được đọc, hãy trả lời bằng thông tin đã có.")
        ctx.pages_left -= 1
        try:
            page = _pages.get(self.url)
            if page is None:
                page = await _fetch_page(self.url)
                if page.text:
                    _pages.put(self.url, page)
        except pdf.ScannedPdf as scan:
            page = Page(await self._read_scan(scan, ctx))
        except Exception as exc:
            logger.info("Không đọc được %s: %r", self.url, exc)
            page = Page("")
        if not page.text and not page.files:
            ctx.pages_left += 1
            raise ToolError("Không đọc được trang này, hãy chọn trang khác.")
        # Tiêu đề của trang cho biết "Phụ lục 2" là của văn bản nào
        for url, name in page.files.items():
            ctx.web_results.setdefault(url, {"url": url, "title": f"{name} - {result['title']}"})
        limit = min(MAX_PAGE_CHARS, self._max_chars)
        files = rows_that_fit([f"{name}: {url}" for url, name in page.files.items()], limit // 4) if page.files else []
        listed = "\n".join(["\n\nFile PDF trong trang, đọc được bằng read_page:", *files]) if files else ""
        note, _, body = page.text.partition("\n\n") if page.text.startswith(pdf.SCAN_NOTE[:20]) else ("", "", page.text)
        text = await asyncio.to_thread(excerpt, body, limit - len(listed) - len(note) - 2, ctx.question)
        text = f"{note}\n\n{text}" if note else text
        ctx.add_sources([{
            "url": self.url, "title": result["title"], "description": result.get("description") or "", "text": text}])
        return text + listed

    async def _read_scan(self, scan: pdf.ScannedPdf, ctx: RunContext) -> str:
        try:
            if ocr.providers():
                return await pdf.read_scan(scan.data, ctx.usage_of(SCAN_READER))
        except Exception as exc:
            logger.warning("Không nhận dạng được %s: %r", self.url, exc)
        ctx.pages_left += 1
        raise ToolError("File PDF này là bản scan, không có chữ đọc được. Đừng đọc lại; "
                        "hãy tìm trang khác có cùng nội dung hoặc đưa URL này vào báo cáo.")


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


@dataclass
class Page:
    text: str
    files: dict[str, str] = field(default_factory=dict)  # Các file PDF có link trong trang: URL → tên


async def _fetch_page(url: str) -> Page:
    async with asyncio.timeout(PAGE_SECONDS):
        content = await _download(url)
    if not content:
        return Page("")
    if content.startswith(b"%PDF"):
        return Page(await asyncio.to_thread(pdf.extract_text, content))
    text = await asyncio.to_thread(trafilatura.extract, content, url=url, include_tables=True, favor_recall=True)
    return Page((text or "")[:MAX_FETCHED_CHARS], await asyncio.to_thread(_pdf_links, content, url))


def _pdf_links(content: bytes, base: str) -> dict[str, str]:
    try:
        # Trang không khai báo bảng mã thì lxml đọc sai chữ tiếng Việt
        links = html.fromstring(decode_file(content).encode(), parser=html.HTMLParser(encoding="utf-8")).xpath("//a[@href] | //iframe[@src] | //embed[@src] | //object[@data]")
    except (etree.LxmlError, ValueError):
        return {}
    files: dict[str, str] = {}
    for link in links:
        try:
            url = urldefrag(urljoin(base, (link.get("href") or link.get("src") or link.get("data") or "").strip())).url
            parts = urlparse(url)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not parts.path.lower().endswith(".pdf"):
            continue
        # Chữ của link thường chỉ là "tại đây", "Tải về" nên kèm tên file
        filename = re.sub(r"[-_\s]+", " ", unquote(parts.path.rsplit("/", 1)[-1])[:-4]).strip()
        label = " ".join(link.text_content().split())[:150]
        same = search_key(filename).startswith(search_key(re.sub(r"[-_]+", " ", label)))
        files.setdefault(url, filename if same else f"{label} ({filename})")
    return dict(list(files.items())[:MAX_FILES])


async def _download(url: str) -> bytes:
    """HTML của trang, cắt ở MAX_PAGE_BYTES, hoặc file PDF không quá MAX_PDF_BYTES. Trang tìm được có thể chuyển hướng tới bất cứ đâu, kể cả mạng nội bộ."""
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
                if response.is_error:  # Trang báo lỗi không phải nội dung cần đọc, càng không được lưu tạm
                    return b""
                kind = response.headers.get("content-type", "").lower()
                is_html = "html" in kind
                if not is_html and "pdf" not in kind and "octet-stream" not in kind:
                    return b""
                if response.headers.get("content-encoding", "identity").lower() not in ("identity", "gzip"):
                    return b""
                page = bytearray()
                async for part in response.aiter_bytes():
                    page += part
                    if not is_html and (len(page) > MAX_PDF_BYTES or not page.startswith(b"%PDF"[:len(page)])):
                        return b""  # PDF bị cắt thì không mở được, khác với HTML
                    if is_html and len(page) >= MAX_PAGE_BYTES:
                        break
                return bytes(page[:MAX_PAGE_BYTES] if is_html else page)
            finally:
                await response.aclose()
    return b""
