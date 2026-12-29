"""Chuyển data/universities/raw.json (HTML đã crawl) thành universities.json (Markdown).

    pip install crawl4ai && python scripts/format_universities.py

Sau đó chạy `make import` để nạp vào database.
"""

import json
from pathlib import Path

from crawl4ai import DefaultMarkdownGenerator

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "universities"
YEARS = ("2025", "2024", "2023", "2022", "2021", "2020")
ADMISSION_MARKER = "II. Các ngành tuyển sinh"
MARKERS = (*(f"{heading}**{ADMISSION_MARKER}**" for heading in ("### ", "## ", "# ", "")), ADMISSION_MARKER)

generator = DefaultMarkdownGenerator(content_filter=None, options={
    "ignore_links": False, "escape_html": True, "ignore_images": False,
    "skip_internal_links": False, "include_sup_sub": False,
})


def to_markdown(html: str) -> str:
    return generator.generate_markdown(input_html=html, base_url="").raw_markdown if html.strip() else ""


def split_fee(content: str) -> tuple[str, str]:
    """Trang nguồn để chung học phí và các ngành tuyển sinh trong một khối."""
    for marker in MARKERS:
        if marker in content:
            fee, majors = content.split(marker, 1)
            return fee.strip(), marker + majors.strip()
    return content, ""


def score_table(majors: list[dict]) -> str:
    if not majors:
        return "Chưa có thông tin điểm chuẩn"
    header = ["**Mã ngành**", "**Tên ngành**", *(f"**{year}**" for year in YEARS)]
    lines = [" | " + " | ".join(header) + " | ", " | " + "|".join("-" for _ in header) + " | "]
    for major in majors:
        scores = [str(major.get("scores", {}).get(year, "-")) for year in YEARS]
        lines.append("| " + " | ".join([major.get("code", ""), major.get("name", ""), *scores]) + " |")
    return "\n".join(lines)


def format_record(raw: dict) -> dict:
    fee, admission_majors = split_fee(to_markdown(raw.get("fee", "")))
    return {
        **{key: raw.get(key, "") for key in
           ("name", "universityCode", "acronym", "type", "address", "phone", "website")},
        "city": ", ".join(raw.get("city", [])),
        "majors": score_table(raw.get("universityMajors", [])),
        **{key: to_markdown(raw.get(key, "")) for key in ("method", "profile", "target", "region")},
        "fee": fee,
        "admission_majors": admission_majors,
    }


if __name__ == "__main__":
    records = json.loads((DATA_DIR / "raw.json").read_text(encoding="utf-8"))
    formatted = [format_record(record) for record in records]
    (DATA_DIR / "universities.json").write_text(
        json.dumps(formatted, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã xử lý {len(formatted)} trường")
