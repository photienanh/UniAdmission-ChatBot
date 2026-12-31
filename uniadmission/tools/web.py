"""Các tool tìm trên web: Brave Search xếp hạng lại bằng embedding, và đọc nội dung trang, file PDF."""

import asyncio
import hashlib
import logging
import math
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
from uniadmission.rag.chunking import split_chunks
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
MAX_PDF_BYTES = 50_000_000  # Tờ giới thiệu vài trang cũng có thể nặng 45 MB; chi phí do số trang quyết định, xem pdf.py
MAX_IMAGE_BYTES = 10_000_000
MAX_IMAGES = 12  # Số ảnh được tải ở mỗi trang
MAX_TEXT_WITH_IMAGES = 1_500  # Trang nhiều chữ hơn thì ảnh thường chỉ để minh hoạ
IMAGES = "#anh-trong-trang"  # Thêm vào URL của trang để gọi các ảnh của nó như một file
SCAN_READER = "Đọc PDF scan"  # Tên trong thống kê token
MAX_FILES = 10  # Số file PDF được nêu ở mỗi trang
MAX_PARTS = 20  # Đủ cho trang dài nhất được tải về mà mỗi phần vẫn đọc được trọn vẹn
PART_SHARE = 0.9  # So với giới hạn mỗi lần đọc, để một phần đọc được trọn vẹn
MAX_PART_NAME, MIN_PART_NAME = 200, 40
MAX_HEADING = 60  # Dòng ngắn hơn mức này có thể là tiêu đề
PARTS = ("\n\nTrên đây chỉ là phần trích của một trang dài. Muốn đếm, liệt kê đủ, tìm cao nhất thấp nhất hoặc kết luận là "
         "trang không có thông tin thì phải đọc trọn phần tương ứng, bằng mã đứng đầu mỗi dòng:")
MAX_REDIRECTS = 5
PAGE_SECONDS = 15
MAX_RESULTS = 8
BRAVE_INTERVAL = 1.05
CACHE_SECONDS = 3 * 3600  # Hỏi lại chuyện vừa tra thì không tải lại; ngắn để thông báo mới vẫn được thấy trong ngày
MIN_IMAGE_SIZE = 300  # Theo thuộc tính width, height; ảnh văn bản hay được thu nhỏ khi hiển thị
_IMAGE_FILE = re.compile(r"\.(?:jpe?g|png|webp)$", re.I)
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
    """Đọc nội dung một trang web hoặc file PDF có trong kết quả của search_web, hoặc file, phần nêu ở cuối trang đã đọc."""

    url: str = Field(description="URL lấy nguyên văn từ kết quả của search_web hoặc từ danh sách file của trang đã đọc, hoặc mã một phần của trang dài")

    @property
    def label(self) -> str:
        return f"Đọc {urlparse(self.url).hostname or 'tiếp phần còn lại của trang'}"

    async def run(self, ctx: RunContext) -> str:
        # Chỉ đọc trang do máy tìm kiếm trả về và file có link trong đó: model không được tự chọn địa chỉ, ví dụ mạng nội bộ
        result = ctx.web_results.get(self.url)
        if result is None:
            raise ToolError("Chỉ đọc được URL có trong kết quả của search_web hoặc danh sách file của trang đã đọc.")
        if ctx.pages_left <= 0:
            raise ToolError("Đã hết số trang được đọc, hãy trả lời bằng thông tin đã có.")
        ctx.pages_left -= 1
        try:
            page = Page(result["text"]) if "text" in result else _pages.get(self.url)
            if images := result.get("images"):
                raise pdf.ScannedPdf(await _fetch_images(images))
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
            ctx.web_results.setdefault(url, {
                "url": url, "title": f"{name} - {result['title']}", "images": page.images if url.endswith(IMAGES) else []})
        limit = min(MAX_PAGE_CHARS, self._max_chars)
        files = rows_that_fit([f"{name}: {url}" for url, name in page.files.items()], limit // 4) if page.files else []
        listed = "\n".join(["\n\nFile trong trang, đọc được bằng read_page:", *files]) if files else ""
        note, _, body = page.text.partition("\n\n") if page.text.startswith(pdf.SCAN_NOTE[:20]) else ("", "", page.text)
        room = limit - len(listed) - len(note) - 2
        if len(body) > room and "text" not in result:
            parts = _parts(body, int(limit * PART_SHARE))
            for code, (name, part) in parts.items():
                ctx.web_results.setdefault(code, {
                    "url": code, "title": f"{result['title']} ({name})", "source": self.url, "text": f"{note}\n\n{part}" if note else part})
            # Nhiều phần thì tên ngắn lại, để phần nào cũng có trong danh sách
            size = max(MIN_PART_NAME, min(MAX_PART_NAME, limit // 4 // len(parts) - len(next(iter(parts))) - 3))
            names = rows_that_fit([f"{code}: {name[:size]}" for code, (name, _) in parts.items()], limit // 4)
            listed += "\n".join([PARTS, *names])
            room = limit - len(listed) - len(note) - 2
        text = await asyncio.to_thread(excerpt, body, room, ctx.question)
        text = f"{note}\n\n{text}" if note else text
        ctx.add_sources([{
            "url": result.get("source", self.url).removesuffix(IMAGES), "title": result["title"], "description": result.get("description") or "", "text": text}])
        return text + listed

    async def _read_scan(self, scan: pdf.ScannedPdf, ctx: RunContext) -> str:
        try:
            if ocr.providers():
                return await pdf.read_scan(scan.data, ctx.usage_of(SCAN_READER))
        except Exception as exc:
            logger.warning("Không nhận dạng được %s: %r", self.url, exc)
        ctx.pages_left += 1
        raise ToolError("File này là bản scan, không có chữ đọc được. Đừng đọc lại; "
                        "hãy tìm trang khác có cùng nội dung hoặc đưa URL này vào báo cáo.")


WEB_TOOLS: tuple[type[Tool], ...] = (search_web, read_page)


async def _brave_search(client: httpx.AsyncClient, query: str, published_within: str) -> list[dict]:
    params = {"q": query, "count": 20, "search_lang": "vi", "safesearch": "moderate", "text_decorations": "false"}
    if published_within != "any":
        params["freshness"] = {"month": "pm", "year": "py"}[published_within]

    global _brave_last_call
    # Thử lại một lần khi mạng hay máy chủ lỗi nhất thời, hoặc bị từ chối vì đồng hồ hai bên lệch nhau
    for last in (False, True):
        async with _brave_lock:
            await asyncio.sleep(max(0, _brave_last_call + BRAVE_INTERVAL - time.monotonic()))
            try:
                response = await client.get(
                    BRAVE_URL,
                    headers={"X-Subscription-Token": settings.brave_api_key, "Accept": "application/json"},
                    params=params,
                )
            except httpx.TransportError as exc:
                if last:
                    raise
                logger.info("Brave Search lỗi, thử lại: %r", exc)
                continue
            finally:
                _brave_last_call = time.monotonic()
        if response.status_code != 429 and response.status_code < 500:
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
    files: dict[str, str] = field(default_factory=dict)  # Các file đọc thêm được: URL → tên
    images: list[str] = field(default_factory=list)  # URL các ảnh có thể là ảnh chụp văn bản


def _parts(text: str, size: int) -> dict[str, tuple[str, str]]:
    """Cả trang chia thành các phần liền nhau: mã → (tên, nội dung). Trang rất dài thì mỗi phần dài hơn `size`.

    Mã lấy theo nội dung nên hai địa chỉ của cùng một trang cho ra kết quả giống hệt nhau.
    """
    key = hashlib.md5(text.encode()).hexdigest()[:6]
    chunks = split_chunks(text, max(size, math.ceil(len(text) / MAX_PARTS)))
    return {f"trang-{key}-phan-{i}": (_part_name(chunk), chunk) for i, chunk in enumerate(chunks, 1)}


def _part_name(text: str) -> str:
    """Các dòng ngắn giống tiêu đề, để LLM đoán được phần đó nói về gì."""
    lines = [line.strip() for line in text.splitlines()]
    titles = [line for line in lines if len(line) <= MAX_HEADING and not line.startswith(("|", "-")) and not line.endswith((".", ",", ";"))]
    return "; ".join(dict.fromkeys(titles or lines[:1]))[:MAX_PART_NAME]


async def _fetch_page(url: str) -> Page:
    async with asyncio.timeout(PAGE_SECONDS):
        content = await _download(url)
    if not content:
        return Page("")
    if content.startswith(b"%PDF"):
        return Page(await asyncio.to_thread(pdf.extract_text, content))
    text = await asyncio.to_thread(trafilatura.extract, content, url=url, include_tables=True, favor_recall=True)
    text = (text or "")[:MAX_FETCHED_CHARS]
    files, images = await asyncio.to_thread(_attachments, content, url, len(text) <= MAX_TEXT_WITH_IMAGES)
    return Page(text, files, images)


async def _fetch_images(urls: list[str]) -> list[bytes]:
    async with asyncio.timeout(PAGE_SECONDS):
        found = await asyncio.gather(*(_download(url, image=True) for url in urls), return_exceptions=True)
    return [data for data in found if isinstance(data, bytes) and data]


def _attachments(content: bytes, base: str, with_images: bool) -> tuple[dict[str, str], list[str]]:
    """Các file đọc thêm được, và các ảnh trong bài nếu cần."""
    try:
        # Trang không khai báo bảng mã thì lxml đọc sai chữ tiếng Việt
        tree = html.fromstring(decode_file(content).encode(), parser=html.HTMLParser(encoding="utf-8"))
    except (etree.LxmlError, ValueError):
        return {}, []
    files = _pdf_links(tree, base)
    images = _images(tree, base) if with_images else []
    if images:
        # Tên file ("QD-hoc-phi-2026") giúp LLM đoán ảnh có đáng đọc không
        name = unquote(urlparse(images[0]).path.rsplit("/", 1)[-1])
        files = {f"{base}{IMAGES}": f"{len(images)} ảnh trong bài, có thể là ảnh chụp văn bản ({name})", **files}
    return files, images


def _images(tree: html.HtmlElement, base: str) -> list[str]:
    """Ảnh nằm trong bài. Bỏ ảnh ở đầu, chân, cột bên, ảnh dẫn sang bài khác, và ảnh ghi rõ là nhỏ."""
    found: dict[str, None] = {}
    for image in tree.xpath("//img[not(ancestor::header or ancestor::footer or ancestor::nav or ancestor::aside)]"):
        link = next((a.get("href") or "" for a in image.iterancestors("a")), "")
        if link and not _IMAGE_FILE.search(urlparse(link).path):
            continue
        if any((image.get(side) or "").isdigit() and int(image.get(side)) < MIN_IMAGE_SIZE for side in ("width", "height")):
            continue
        # Ảnh tải dần để địa chỉ thật ở thuộc tính khác
        source = next((v for k in ("data-src", "data-lazy-src", "data-original", "src")
                       if (v := (image.get(k) or "").strip()) and not v.startswith("data:")), "")
        try:
            url = urldefrag(urljoin(base, source)).url
            parts = urlparse(url)
        except ValueError:
            continue
        if source and parts.scheme in ("http", "https") and _IMAGE_FILE.search(parts.path):
            found.setdefault(url)
    return list(found)[:MAX_IMAGES]


def _pdf_links(tree: html.HtmlElement, base: str) -> dict[str, str]:
    links = tree.xpath("//a[@href] | //iframe[@src] | //embed[@src] | //object[@data]")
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


async def _download(url: str, image: bool = False) -> bytes:
    """HTML của trang, cắt ở MAX_PAGE_BYTES, hoặc file PDF không quá MAX_PDF_BYTES; `image` thì chỉ nhận ảnh. Trang tìm được có thể chuyển hướng tới bất cứ đâu, kể cả mạng nội bộ."""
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
                is_html = "html" in kind and not image
                if not (kind.startswith("image/") if image else is_html or "pdf" in kind or "octet-stream" in kind):
                    return b""
                if response.headers.get("content-encoding", "identity").lower() not in ("identity", "gzip"):
                    return b""
                page = bytearray()
                async for part in response.aiter_bytes():
                    page += part
                    if image:
                        if len(page) > MAX_IMAGE_BYTES:
                            return b""
                    elif not is_html and (len(page) > MAX_PDF_BYTES or not page.startswith(b"%PDF"[:len(page)])):
                        return b""  # PDF bị cắt thì không mở được, khác với HTML
                    if is_html and len(page) >= MAX_PAGE_BYTES:
                        break
                return bytes(page[:MAX_PAGE_BYTES] if is_html else page)
            finally:
                await response.aclose()
    return b""
