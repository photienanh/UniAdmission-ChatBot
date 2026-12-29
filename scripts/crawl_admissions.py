"""Lấy thông tin tuyển sinh và học phí của các trường đại học cả nước vào data/universities/admissions.json.

    .venv/bin/python -m scripts.crawl_admissions     # khoảng 20 phút, mỗi giây một trang

Mỗi trường có giới thiệu, phương thức xét tuyển, chỉ tiêu từng ngành và học phí từng ngành. Chạy cùng lúc với
crawl_scores rồi sửa SCORES_DATE và chạy `make import`. Nguồn: diemthi.tuyensinh247.com.
"""

import json
import re
from typing import Any, Iterator

import lxml.html

from scripts.crawl_scores import SITE, Downloader, crawl, text

METHOD_NAMES = {
    1: "Điểm thi THPT", 2: "Điểm ĐGNL V-ACT (ĐHQG TP.HCM)", 3: "Điểm học bạ", 4: "Điểm thi riêng",
    5: "Điểm ĐGNL HSA (ĐHQG Hà Nội)", 6: "Điểm Đánh giá tư duy TSA (Bách khoa Hà Nội)", 7: "Điểm ĐGNL SPT (ĐH Sư phạm Hà Nội)",
    8: "Điểm ĐGNL H-SCA (ĐH Sư phạm TP.HCM)", 9: "Bài thi đánh giá của Bộ Công an", 10: "Xét tuyển kết hợp",
    11: "Xét tuyển thẳng, ưu tiên xét tuyển", 12: "Chứng chỉ quốc tế", 13: "Điểm đánh giá đầu vào V-SAT",
    14: "Điểm xét tốt nghiệp THPT", 15: "Điểm ĐGNL QDA (Bộ Quốc phòng)", 16: "Điểm ĐGNL SP2E (ĐH Sư phạm Hà Nội 2)"}


def page_data(html: str) -> dict[str, Any]:
    """Các khối dữ liệu của trang. Mỗi khối là `id:json`, hoặc `id:T<số byte hệ 16>,<chữ>` với chuỗi dài."""
    pushed = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html)
    data = "".join(json.loads(f'"{part}"') for part in pushed).encode()
    blocks: dict[str, Any] = {}
    start = 0
    while (colon := data.find(b":", start)) >= 0:
        key = data[start:colon].decode().strip()
        if data[colon + 1:colon + 2] == b"T":
            comma = data.index(b",", colon)
            start = comma + 1 + int(data[colon + 2:comma], 16)
            blocks[key] = data[comma + 1:start].decode()
        else:
            end = data.find(b"\n", colon)
            end = len(data) if end < 0 else end
            try:
                blocks[key] = json.loads(data[colon + 1:end])
            except ValueError:
                pass  # Khối nạp mã nguồn hoặc CSS, không phải dữ liệu
            start = end + 1
    return blocks


def _resolve(blocks: dict[str, Any], value: Any) -> Any:
    """Thay các tham chiếu `$id` bằng nội dung của khối đó."""
    if isinstance(value, dict):
        return {k: _resolve(blocks, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(blocks, v) for v in value]
    if isinstance(value, str) and value.startswith("$"):
        return _resolve(blocks, blocks[value[1:]]) if value[1:] in blocks else None if value == "$undefined" else value
    return value


def _values(node: Any, key: str) -> Iterator[Any]:
    if isinstance(node, dict):
        if key in node:
            yield node[key]
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from _values(child, key)


def find(blocks: dict[str, Any], key: str) -> Any:
    """Giá trị đầu tiên khác rỗng của `key` trong trang."""
    return next((v for raw in _values(list(blocks.values()), key) if (v := _resolve(blocks, raw))), None)


def to_text(html: str | None) -> str:
    """HTML của bài viết thành văn bản, bảng thành `| ô | ô |`."""
    if not html or not html.strip():
        return ""
    root = lxml.html.fromstring(f"<div>{html}</div>")
    for table in reversed(root.xpath(".//table")):
        rows = [[text(cell).replace("|", "/") for cell in row.xpath("./td|./th")] for row in table.xpath(".//tr")]
        rows = [row for row in rows if any(row)]
        lines = [f"| {' | '.join(row)} |" for row in rows]
        if rows:
            lines.insert(1, "|" + "-|" * len(rows[0]))
        table.tail = "\n" + "\n".join(lines) + "\n" + (table.tail or "")
        table.drop_tree()
    for tag in root.xpath(".//p|.//div|.//br|.//li|.//h1|.//h2|.//h3|.//h4|.//h5|.//ul|.//ol"):
        tag.tail = "\n" + (tag.tail or "")
        if tag.tag == "li":
            tag.text = "- " + (tag.text or "").lstrip()
    lines = (re.sub(r"[ \t\r\xa0\u200b\ufeff]+", " ", line).strip() for line in root.text_content().split("\n"))
    return "\n".join(line for line in lines if line.strip("- "))


def parse_admission(html: str) -> dict:
    """Giới thiệu trường, phương thức xét tuyển và danh sách ngành của năm mới nhất."""
    blocks = page_data(html)
    school = find(blocks, "school")
    latest = find(blocks, "schoolInfo") or {}
    methods = [m for m in find(blocks, "admissions") or [] if isinstance(m, dict)]
    majors = find(blocks, "schoolMajors") or []
    methods_year = max((m["year"] for m in methods), default=None)
    majors_year = max((m["year"] for m in majors), default=None)
    parts = [(f"Thông tin mới nhất (năm {latest['year']})" if latest.get("year") else "Thông tin mới nhất",
              to_text(latest.get("top_content")))]
    for method in sorted((m for m in methods if m["year"] == methods_year), key=lambda m: m["priority"] or 0):
        name = to_text(method["method_name"]) or METHOD_NAMES.get(method["method"], "Phương thức khác")
        details = [f"{label}: {content}" if label else content for label, key in (
            ("", "description"), ("Đối tượng", "object"), ("Chỉ tiêu", "quality"), ("Điều kiện", "condition"),
            ("", "regulations"), ("Thời gian", "admission_time"), ("", "other_infomation"),
        ) if (content := to_text(method[key]))]
        parts.append((f"Phương thức {name} - {method['year']}", "\n".join(details) or "Có áp dụng"))
    parts += [(label, to_text(latest.get(key))) for label, key in (
        ("Hồ sơ và thời gian", "time_and_documents"), ("Quy đổi điểm", "score_conversion"),
        ("Lưu ý", "info_need_know"), ("Thông tin khác", "other_infomation"), ("Ghi chú về ngành", "major_note"))]
    return {
        "name": _one_line(school["name"]), "acronym": (school["orther_name"] or "").strip(),
        "province": (school["province_names"] or "").strip(),
        "intro": "\n".join(filter(None, (to_text(school["info_text"]), to_text(school["description"])))),
        "admission_year": methods_year or latest.get("year"),
        "admission": [{"title": title, "text": content} for title, content in parts if content],
        "majors_year": majors_year,
        "majors": _merge_majors([m for m in majors if m["year"] == majors_year]),
        "fee_summary": to_text((school["box_hocphi_content"] or "").replace("\n", "<br>")),
        "fee_text": to_text(latest.get("cost_text")) or to_text(school["cost_text"]),
    }


def _one_line(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip()


def _merge_majors(rows: list[dict]) -> list[dict]:
    """Nguồn lặp lại mỗi ngành theo từng phương thức; gộp lại, giữ mọi tổ hợp môn."""
    majors: dict[tuple, dict] = {}
    for row in rows:
        code, name = (row["display_code"] or row["code"] or "").strip(), _one_line(row["name"])
        major = majors.setdefault((code, name, row["group_name"]), {
            "code": code, "name": name, "group": row["group_name"] or "", "quota": row["quota"], "subjects": []})
        major["quota"] = major["quota"] or row["quota"]
        subjects = re.findall(r"\b[A-Z]{1,2}\d{1,2}\b", row["block"] or "")
        major["subjects"] += [s for s in subjects if s not in major["subjects"]]
    return list(majors.values())


def parse_tuition(html: str) -> dict:
    """Học phí từng ngành, đồng mỗi năm. Ngành chưa có số liệu thì bỏ qua."""
    result = find(page_data(html), "initialResult") or {}
    fees, years = [], set()
    for program in result.get("programs") or []:
        for fee in program["fees"] or []:
            if fee["minCost"] is None:
                continue
            years.add(program["year"])
            fees.append({"program": _one_line(program["name"]), "group": program.get("groupName") or "",
                         "min": fee["minCost"], "max": fee["maxCost"], "note": _one_line("; ".join(fee["notes"] or []))})
    if len(years) > 1:
        raise ValueError(f"Trang học phí có nhiều năm: {years}")
    return {"fees_year": max(years, default=None), "fees": fees}


def collect_admissions(pages: Downloader) -> Iterator[tuple[str, dict | None]]:
    fee_paths = pages.index("hoc-phi-dh")
    # Trang đề án không có danh sách đầy đủ, nhưng dùng cùng tên trong đường dẫn với hai trang kia
    paths = fee_paths | pages.index("diem-chuan")
    for code, path in sorted(paths.items()):
        path = f"/de-an-tuyen-sinh/{path.rsplit('/', 1)[1]}"
        html = pages.get(path)
        if html is None:
            yield code, None
            continue
        record = {"url": SITE + path, **parse_admission(html), "fees_url": "", "fees_year": None, "fees": []}
        if code in fee_paths and (html := pages.get(fee_paths[code])):
            record |= {"fees_url": SITE + fee_paths[code], **parse_tuition(html)}
        yield code, record


if __name__ == "__main__":
    crawl(__doc__.splitlines()[0], "admissions.json", collect_admissions)
