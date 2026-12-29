"""Lấy điểm chuẩn năm mới nhất của các trường đại học cả nước vào data/universities/scores.json.

    .venv/bin/python -m scripts.crawl_scores     # khoảng 10 phút, mỗi giây một trang

Sau đó sửa SCORES_DATE và LATEST_SCORE_YEAR trong uniadmission/tools/universities.py rồi chạy `make import` để nạp vào database. Nguồn: diemthi.tuyensinh247.com.
"""

import argparse
import json
import re
import time
from pathlib import Path
from typing import Callable, Iterator

import httpx
import lxml.html

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "universities"
SITE = "https://diemthi.tuyensinh247.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0 Safari/537.36"}
DELAY = 1.0
TITLE = re.compile(r"Điểm chuẩn theo phương thức (?P<method>.+?) năm (?P<year>\d{4})")


def text(element) -> str:
    return re.sub(r"\s+", " ", element.text_content()).strip()


def parse_page(html: str) -> list[dict]:
    """Mỗi bảng trên trang là một phương thức xét tuyển."""
    tables = []
    for table in lxml.html.fromstring(html).xpath("//table"):
        headings = table.xpath("preceding::*[self::h2 or self::h3][1]")
        title = TITLE.search(text(headings[0])) if headings else None
        rows = [[text(cell) for cell in row.xpath("./td|./th")] for row in table.xpath(".//tr")]
        if not title or not rows or "Tên ngành" not in rows[0]:
            continue
        # Dòng quảng cáo của trang chỉ có một ô
        majors = [dict(zip(rows[0], row)) for row in rows[1:] if len(row) == len(rows[0])]
        if majors:
            tables.append({"method": title["method"], "year": int(title["year"]), "majors": majors})
    return tables


class Downloader:
    """Tải trang, mỗi giây một trang. Có `cache` thì giữ lại trang đã tải để lần sau dùng lại."""

    def __init__(self, cache: Path | None):
        self.cache = cache
        self.client = httpx.Client(headers=HEADERS, timeout=40, follow_redirects=True)

    def get(self, path: str) -> str | None:
        """Nội dung trang, hoặc None nếu trang không tồn tại."""
        saved = self.cache / path.lstrip("/") if self.cache else None
        if saved and saved.exists():
            return saved.read_text(encoding="utf-8")
        time.sleep(DELAY)
        response = self.client.get(SITE + path)
        if response.status_code == 404:
            return None
        html = response.raise_for_status().text
        if saved:
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(html, encoding="utf-8")
        return html

    def index(self, kind: str) -> dict[str, str]:
        """Mã trường → đường dẫn, từ trang danh sách."""
        html = self.get(f"/{kind}.html") or ""
        return {m[1]: m[0] for m in re.finditer(rf"/{kind}/[a-z0-9-]+-([A-Z0-9]+)\.html", html)}


def crawl(description: str, name: str, collect: Callable[[Downloader], Iterator[tuple[str, dict | None]]]) -> None:
    """Chạy `collect` và ghi kết quả vào data/universities/`name`, chỉ khi đã lấy xong mọi trường."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--cache", type=Path, help="thư mục giữ các trang đã tải")
    found = {}
    for code, record in collect(Downloader(parser.parse_args().cache)):
        if record:
            found[code] = record
        print(f"{code}: {'có' if record else 'không có'} dữ liệu", flush=True)
    (DATA_DIR / name).write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Đã lưu {len(found)} trường vào {name}")


def collect_scores(pages: Downloader) -> Iterator[tuple[str, dict | None]]:
    for code, path in sorted(pages.index("diem-chuan").items()):
        tables = parse_page(pages.get(path) or "<html/>")
        yield code, {"url": SITE + path, "tables": tables} if tables else None


if __name__ == "__main__":
    crawl(__doc__.splitlines()[0], "scores.json", collect_scores)
