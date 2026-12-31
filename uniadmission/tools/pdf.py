"""Lấy chữ từ file PDF tải trên mạng; bản scan và ảnh chụp văn bản thì nhờ model đọc từng trang."""

import asyncio
import hashlib
import io
import logging
import re
import threading
import time

import pypdfium2
from PIL import Image

from uniadmission.core.types import Usage
from uniadmission.database.repositories import pdf_texts
from uniadmission.llm import ocr

logger = logging.getLogger(__name__)

MAX_PAGES = 200
MAX_SECONDS = 10
MAX_CHARS = 300_000
MIN_CHARS_PER_PAGE = 20  # Ít hơn thì là ảnh chụp, bản scan
# Máy scan tự nhận dạng chữ mà không biết tiếng Việt: "ĐẠI HỌC KỸ THUẬT" thành "D~I HQC KY THU~T". Số cũng dễ sai theo
GARBLED = re.compile(r"[^\W\d_][~^{}|\\]")
MAX_GARBLED = 0.02  # Tỉ lệ từ như vậy; đo trên các file đọc tốt là 0%, trên file hỏng là 6,7%

MAX_SCANNED_PAGES = 8  # Mỗi trang là một lượt gọi model
MIN_IMAGE_SIDE = 500  # Cạnh ngắn của ảnh nhỏ hơn thì là biểu tượng, ảnh minh hoạ
MAX_IMAGE_RATIO = 2.5  # Ảnh dẹt hơn là banner
MAX_IMAGE_PIXELS = 60_000_000  # File nhỏ vẫn có thể bung ra ảnh khổng lồ
IMAGE_SIDE = 1800  # Số điểm ảnh của cạnh dài: đủ rõ cho chữ nhỏ trong bảng
SCAN_NOTE = ("(Chữ dưới đây do máy nhận dạng từ ảnh scan{part}, có thể sai vài chỗ. Dùng số liệu trong này thì nói rõ điều đó "
             "và đưa URL của file để người dùng đối chiếu.)")

_lock = threading.Lock()  # PDFium không chạy được trên nhiều luồng cùng lúc


class ScannedPdf(Exception):
    """PDF chỉ có ảnh hoặc lớp chữ nhận dạng sai, muốn đọc phải nhận dạng lại. `data` là cả file."""

    def __init__(self, data: bytes):
        super().__init__("PDF là bản scan")
        self.data = data


def extract_text(data: bytes) -> str:
    """Chữ của các trang đầu, trong giới hạn thời gian và độ dài."""
    parts: list[str] = []
    with _lock:
        stop = time.monotonic() + MAX_SECONDS
        document = pypdfium2.PdfDocument(data)
        try:
            for number in range(min(len(document), MAX_PAGES)):
                page = document[number]
                text_page = page.get_textpage()
                parts.append(text_page.get_text_bounded().replace("\r\n", "\n").strip())
                text_page.close()
                page.close()
                if time.monotonic() > stop or sum(map(len, parts)) > MAX_CHARS:
                    break
        finally:
            document.close()
    text = "\n\n".join(filter(None, parts))
    words = text.split()
    if len(text) < MIN_CHARS_PER_PAGE * len(parts) or sum(bool(GARBLED.search(w)) for w in words) > MAX_GARBLED * len(words):
        raise ScannedPdf(data)
    return text[:MAX_CHARS]


_reading: dict[str, asyncio.Task[tuple[str, int]]] = {}  # Các file đang đọc, để hai agent cần cùng một file chỉ trả tiền một lần


async def read_scan(data: bytes | list[bytes], used: Usage) -> str:
    """Chữ trong các trang đầu của bản scan, kèm lời báo rằng nó được nhận dạng từ ảnh. Số token được cộng vào `used`.

    `data`: file PDF, hoặc các ảnh chụp văn bản theo thứ tự trang.
    """
    key = hashlib.sha256(data if isinstance(data, bytes) else b"".join(data)).hexdigest()
    if saved := await pdf_texts.get(key):
        text, total = saved.content, saved.total_pages
    else:
        if key not in _reading:
            _reading[key] = asyncio.create_task(_recognize(key, data, used))
            _reading[key].add_done_callback(lambda task: _forget(key, task))
        # Người dùng bấm dừng thì vẫn đọc và lưu cho xong: các trang đã gửi đi đều bị tính tiền
        text, total = await asyncio.shield(_reading[key])
    part = f", chỉ gồm {MAX_SCANNED_PAGES} trang đầu trong {total} trang" if total > MAX_SCANNED_PAGES else ""
    return f"{SCAN_NOTE.format(part=part)}\n\n{text}"


def _forget(key: str, task: asyncio.Task) -> None:
    del _reading[key]
    if not task.cancelled():
        task.exception()  # Không còn ai chờ thì lỗi cũng đã được ghi log ở nơi gọi model


async def _recognize(key: str, data: bytes | list[bytes], used: Usage) -> tuple[str, int]:
    images, total = await asyncio.to_thread(_render if isinstance(data, bytes) else _shrink, data)
    pages = await asyncio.gather(*(ocr.read_page(image, used) for image in images), return_exceptions=True)
    if all(isinstance(page, BaseException) for page in pages):
        raise pages[0] if pages else ValueError("Không có trang nào")
    text = "\n\n".join(
        f"(Không đọc được trang {number})" if isinstance(page, BaseException) else page for number, page in enumerate(pages, 1))
    if not any(isinstance(page, BaseException) for page in pages):  # Thiếu trang thì lần sau đọc lại
        await pdf_texts.save(key, text, total)
    return text, total


def _shrink(files: list[bytes]) -> tuple[list[bytes], int]:
    """Ảnh JPEG vừa cỡ của các ảnh đầu và tổng số ảnh, bỏ những ảnh không giống trang văn bản."""
    images, total = [], 0
    for file in files:
        try:
            with Image.open(io.BytesIO(file)) as image:
                short, long = sorted(image.size)
                if short < MIN_IMAGE_SIDE or long > MAX_IMAGE_RATIO * short or short * long > MAX_IMAGE_PIXELS:
                    continue
                total += 1
                if len(images) < MAX_SCANNED_PAGES:
                    image = image.convert("RGB")
                    image.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
                    out = io.BytesIO()
                    image.save(out, "JPEG", quality=80)
                    images.append(out.getvalue())
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return images, total


def _render(data: bytes) -> tuple[list[bytes], int]:
    """Ảnh JPEG của các trang đầu và tổng số trang."""
    images = []
    with _lock:
        document = pypdfium2.PdfDocument(data)
        try:
            for number in range(min(len(document), MAX_SCANNED_PAGES)):
                page = document[number]
                file = io.BytesIO()
                page.render(scale=IMAGE_SIDE / max(page.get_size())).to_pil().convert("RGB").save(file, "JPEG", quality=80)
                images.append(file.getvalue())
                page.close()
            return images, len(document)
        finally:
            document.close()
