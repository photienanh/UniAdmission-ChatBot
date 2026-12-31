"""Rút gọn văn bản dài cho vừa context: giữ phần liên quan tới câu hỏi thay vì cắt bỏ phần cuối."""

import math
import re
from collections import Counter

from uniadmission.rag.text import TABLE_RULE, terms

HEAD_SHARE = 0.2  # Phần đầu văn bản thường nói chung về cả mục nên luôn được giữ
MAX_TITLE = 200  # Dòng ngay trên bảng ngắn hơn mức này và kết thúc bằng ":" là tên bảng
MAX_PIECE = 400  # Dòng văn xuôi dài hơn thì tách theo câu
SHORTENED = "(Đã lược bớt "  # Mở đầu mọi lời báo là văn bản không còn đủ
NOTE = SHORTENED + "{count} đoạn ít liên quan{where})"
NOTE_ROOM = 60


def excerpt(text: str, limit: int, query: str, url: str = "") -> str:
    """Các dòng của `text` hợp với `query` nhất, đúng thứ tự gốc, tổng cộng không quá `limit` ký tự."""
    if len(text) <= limit:
        return text
    lines = text.splitlines()
    headers = _table_headers(lines)
    pieces = [(number, piece) for number, line in enumerate(lines) if line.strip() for piece in _split(line)]
    # Dòng đầu bảng chỉ có ích khi có dòng dữ liệu đi kèm nên được thêm theo, không tự chọn
    wanted = [i for i, (number, _) in enumerate(pieces) if number not in headers.get(number, ())]
    scores = _scores([piece for _, piece in pieces], query)

    where = f"; xem đủ tại {url}" if url else ""
    room = limit - len(where) - NOTE_ROOM
    kept: set[int] = set()  # Vị trí trong `pieces`
    shown: set[int] = set()  # Số dòng đầu bảng đã tính vào `room`

    def keep(order: list[int], room: int) -> int:
        for i in order:
            number, piece = pieces[i]
            new_headers = [h for h in headers.get(number, ()) if h not in shown]
            cost = len(piece) + 1 + sum(len(lines[h]) + 1 for h in new_headers)
            if i not in kept and cost <= room:
                kept.add(i)
                shown.update(new_headers)
                room -= cost
        return room

    head_room = int(room * HEAD_SHARE)
    room -= head_room - keep(wanted, head_room)
    room = keep(sorted((i for i in wanted if scores[i] > 0), key=lambda i: -scores[i]), room)
    keep(wanted, room)

    result: dict[int, str] = {h: lines[h] for h in shown}
    for i in sorted(kept):
        number, piece = pieces[i]
        result[number] = f"{result[number]} {piece}" if number in result else piece
    note = NOTE.format(count=len(wanted) - len(kept), where=where)
    return "\n".join([*(result[number] for number in sorted(result)), note])


def excerpts(texts: list[tuple[str, str]], limit: int, query: str) -> list[str]:
    """Rút gọn nhiều cặp (văn bản, url) để tổng không quá `limit`: mục ngắn giữ nguyên, phần thừa chia cho mục dài."""
    left, share = limit, limit
    for number, length in enumerate(sorted(len(text) for text, _ in texts)):
        share = left // (len(texts) - number)
        if length > share:
            break
        left -= length
    return [excerpt(text, share, query, url) for text, url in texts]


def rows_that_fit(rows: list[str], limit: int, separator: str = "\n") -> list[str]:
    """Các dòng đầu có tổng độ dài không quá `limit`, ít nhất một dòng."""
    for count, row in enumerate(rows):
        limit -= len(row) + len(separator)
        if limit < 0:
            return rows[:max(1, count)]
    return rows


def _table_headers(lines: list[str]) -> dict[int, tuple[int, ...]]:
    """Với mỗi dòng của bảng: số dòng của tên bảng (nếu có), của tên cột và của hàng gạch ngang.

    Tên bảng thường là chỗ duy nhất ghi năm: "Các ngành tuyển sinh năm 2026:".
    """
    headers, current = {}, None
    for number, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            current = None
        elif TABLE_RULE.fullmatch(line) and number and lines[number - 1].lstrip().startswith("|"):
            title = next((n for n in range(number - 2, -1, -1) if lines[n].strip()), None)
            if title is not None and len(lines[title]) <= MAX_TITLE and lines[title].rstrip().endswith(":"):
                current = (title, number - 1, number)
            else:
                current = (number - 1, number)
            headers.update(dict.fromkeys(current, current))
        if current:
            headers[number] = current
    return headers


def _split(line: str) -> list[str]:
    if len(line) <= MAX_PIECE or line.lstrip().startswith("|"):
        return [line]
    return re.split(r"(?<=[.;!?])\s+", line)


def _scores(pieces: list[str], query: str) -> list[float]:
    """Tổng độ hiếm của các từ trong `query` có ở từng đoạn: từ mà đoạn nào cũng có thì không giúp phân biệt."""
    wanted = set(terms(query))
    found = [wanted.intersection(terms(piece)) for piece in pieces]
    counts = Counter(term for group in found for term in group)
    return [sum(math.log(len(pieces) / counts[term]) for term in group) for group in found]
