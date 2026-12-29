"""Làm sạch văn bản crawl được và tách từ để tìm theo từ khoá."""

import re
import unicodedata

PLACEHOLDER = re.compile(r"đang cập nhật|chưa có thông tin điểm chuẩn", re.I)
TABLE_RULE = re.compile(r"[|\s:-]*-[|\s:-]*")
MAJORS_HEADING = re.compile(r"[#*\s]*\bII\. (?:Các )?ngành tuyển sinh[*:]*", re.I)
WORD = re.compile(r"\w+(?:\.\d+)*")


def strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if not unicodedata.combining(c))


def search_key(text: str) -> str:
    """Dạng chữ thường, không dấu, không dấu câu của một tên."""
    return " ".join(WORD.findall(strip_accents(text).lower()))


def clean(text: str) -> str:
    """Bỏ ký hiệu Markdown, link và dòng quảng cáo; mục chỉ ghi "Đang cập nhật" thành chuỗi rỗng."""
    text = unicodedata.normalize("NFC", text.replace("\u00ad", "").replace("\xa0", " "))
    text = MAJORS_HEADING.sub("\n", text)  # Trang nguồn viết liền tiêu đề này với dòng sau
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*tuyensinhso\.vn[^)]*\)", r"\1", text)  # Link nội bộ của trang nguồn
    text = re.sub(r"(https?://\S+)|\*\*|__|(?<!\w)_|_(?!\w)", lambda m: m[1] or "", text)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^[#*•\s]+(?=\S)|^#+$", "", line)
        line = re.sub(r"[ \t]+", " ", line).strip(" *#")
        if not re.match(r"xem thêm", line, re.I):
            lines.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return text if re.search(r"[^\W_]", PLACEHOLDER.sub("", text)) else ""


def newest_year(text: str, latest: int) -> int | None:
    """Năm gần nhất mà nội dung nói tới, không tính năm sau `latest` (lộ trình) và năm của văn bản pháp luật."""
    text = re.sub(r"\S*/\d{4}/\S*|\d{1,2}[/-]\d{1,2}[/-]\d{4}|tháng \d{1,2} năm \d{4}|https?://\S+", " ", text)
    years = [int(y) for y in re.findall(r"\b(20[12]\d)\b", text) if int(y) <= latest]
    return max(years, default=None)


def terms(text: str) -> list[str]:
    """Từ đơn và cụm hai từ liền nhau, có dấu và không dấu.

    Cụm hai từ cần cho tiếng Việt vì từng âm tiết rất ít nghĩa: "hàm" ở đâu cũng có, "hàm mặt" thì không.
    """
    found: set[str] = set()
    for line in unicodedata.normalize("NFC", text).lower().splitlines():
        for part in re.split(r"[|.;:!?()]\s", line):
            words = WORD.findall(part)
            for group in (words, [strip_accents(w) for w in words]):
                found.update(group)
                found.update(f"{a} {b}" for a, b in zip(group, group[1:]))
    return sorted(found)
