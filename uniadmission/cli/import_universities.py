"""Nạp data/universities/ vào PostgreSQL: `make import`. Chạy lại sẽ thay toàn bộ dữ liệu cũ.

Lần đầu mất khoảng 10 phút để tính embedding; các lần sau chỉ tính cho đoạn mới hoặc đã sửa.
"""

import asyncio
import json
import re

from uniadmission.core.config import ROOT_DIR
from uniadmission.database.connection import engine, run_migrations
from uniadmission.database.repositories import universities as repo
from uniadmission.llm.embeddings import embed_passages
from uniadmission.rag.chunking import CHUNK_CHARS, passage, split_chunks
from uniadmission.rag.text import clean, newest_year, search_key, terms
from uniadmission.tools.provinces import campus_province, current_province
from uniadmission.tools.universities import DATA_DATE, DATA_URL, LATEST_SCORE_YEAR, METHODS, SCORES_DATE, UNITS_PER_YEAR

DATA_DIR = ROOT_DIR / "data" / "universities"
MAJOR_LIST_CHARS = 300  # Danh sách tên ngành cắt ngắn hơn để tìm được đúng ngành
# Tên các nghị định về học phí có đủ chữ "miễn, giảm, hỗ trợ học phí" dù trường không miễn gì, làm nhiễu tìm kiếm
LAW_TITLE = re.compile(
    r"(?:quy định )?về (?:cơ chế thu, quản lý học phí|chính sách học phí)[^.\n]{0,400}?lĩnh vực giáo dục(?:,? (?:và )?đào tạo)?", re.I)
# Khi đã có bản mới, bản cũ vẫn được tìm ở những phần mà bản mới thường không có: loại hình, điện thoại, chính sách
# miễn giảm học phí, hồ sơ và đối tượng. Kết quả tìm kiếm luôn ghi năm của từng đoạn
KEPT_SECTIONS = {"thong_tin_chung", "hoc_phi"}
KEPT_LABELS = {"Hồ sơ xét tuyển", "Đối tượng tuyển sinh", "Phạm vi tuyển sinh"}
# Các trường mà universities.json ghi sai, thiếu hoặc dùng mã cũ. LBH là mã của Sĩ quan Lục quân 2
SITE_CODES = {"Đại học Thương mại": "TMU", "Sĩ quan Pháo binh": "PBH", "Học viện Dân tộc": "HVD",
              "Học viện Thiết kế và Thời trang London": "LCDF"}
# Trang nguồn bỏ trống tỉnh của các trường này
PROVINCE_FIXES = {"QSP": "Bến Tre", "DTP": "Lào Cai", "LBS": "Đồng Nai", "HFH": "Hà Nội"}

GENERAL_FIELDS = {
    "name": "Tên trường", "universityCode": "Mã trường", "acronym": "Tên viết tắt", "type": "Loại hình",
    "address": "Địa chỉ", "phone": "Số điện thoại", "website": "Website", "city": "Tỉnh thành",
}
ADMISSION_FIELDS = {
    "method": "Phương thức xét tuyển", "profile": "Hồ sơ xét tuyển", "target": "Đối tượng tuyển sinh",
    "region": "Phạm vi tuyển sinh", "admission_majors": "Các ngành tuyển sinh",
}


def build_sections(record: dict) -> dict[str, str]:
    """Các mục có nội dung của một trường. Mục trống bị bỏ để agent chuyển sang tìm trên web."""
    def join(fields: dict[str, str], template: str, separator: str) -> str:
        parts = ((label, clean(record.get(key, ""))) for key, label in fields.items())
        return separator.join(template.format(label, value) for label, value in parts if value)

    sections = {
        "thong_tin_chung": join(GENERAL_FIELDS, "{}: {}", "\n"),
        "hoc_phi": clean(record.get("fee", "")),
        "diem_chuan": clean(record.get("majors", "")),
        "tuyen_sinh": join(ADMISSION_FIELDS, "{}:\n{}", "\n\n"),
    }
    return {name: content for name, content in sections.items() if content}


def parse_scores(table: str) -> list[dict]:
    """Tách bảng điểm chuẩn `| mã | tên | năm... |` thành từng dòng (ngành, năm, điểm)."""
    years: list[int] = []
    rows: dict[tuple, dict] = {}
    for line in table.splitlines():
        cells = [cell.strip(" *") for cell in line.strip().strip("|").split("|")]
        if cells[0] == "Mã ngành":
            years = [int(cell) for cell in cells[2:]]
        elif years and len(cells) >= len(years) + 2:
            # Mã ngành có thể chứa dấu "|" nên đếm cột từ phải sang
            major = cells[-len(years) - 1]
            for year, cell in zip(years, cells[-len(years):]):
                # Dưới 10 không phải điểm chuẩn mà là lỗi của nguồn
                if re.fullmatch(r"\d+(\.\d+)?", cell) and 10 <= float(cell) <= 1200 and major:
                    row = {"major": major, "major_key": search_key(major), "subjects": "",
                           "method": METHODS["thpt"], "year": year, "score": float(cell), "note": ""}
                    rows[tuple(row.values())] = row
    return list(rows.values())


def latest_scores(tables: list[dict]) -> list[dict]:
    """Điểm chuẩn năm mới nhất từ scores.json, gộp các dòng chỉ khác tổ hợp môn."""
    rows: dict[tuple, dict] = {}
    for table in tables:
        if table["year"] != LATEST_SCORE_YEAR:
            continue  # Trường chưa công bố, trang nguồn hiện năm cũ
        for major in table["majors"]:
            # Có cột riêng theo thang của phương thức thì dùng cột đó, "Điểm chuẩn" là điểm quy đổi về thang 30
            own_scale = [value for key, value in major.items() if key.startswith("Điểm chuẩn ") and value]
            score = own_scale[0] if own_scale else major["Điểm chuẩn"]
            if not re.fullmatch(r"\d+(\.\d+)?", score):
                continue
            key = (major["Tên ngành"], table["method"], score, major.get("Ghi chú", ""))
            row = rows.setdefault(key, {
                "major": key[0], "major_key": search_key(key[0]), "subjects": "", "method": key[1], "year": table["year"],
                "score": float(score), "note": key[3]})
            subjects = [*row["subjects"].split("; "), *major["Tổ hợp môn"].split("; ")]
            row["subjects"] = "; ".join(dict.fromkeys(s for s in subjects if s))
    return list(rows.values())


def latest_score_table(scores: list[dict]) -> str:
    """Bảng mỗi dòng một ngành, mỗi cột một phương thức."""
    methods = list(dict.fromkeys(row["method"] for row in scores))
    majors: dict[str, dict[str, list[str]]] = {}
    for row in scores:
        cells = majors.setdefault(row["major"], {})
        if row["subjects"] and row["method"] == METHODS["thpt"]:
            cells.setdefault("subjects", []).append(row["subjects"])
        note = f" ({row['note'][:80]})" if row["note"] else ""
        cells.setdefault(row["method"], []).append(f"{row['score']:g}{note}")
    header = ["Tên ngành", "Tổ hợp thi THPT", *methods]
    return "\n".join([
        f"Điểm chuẩn năm {LATEST_SCORE_YEAR}, mỗi cột theo thang điểm của phương thức đó", "",
        "| " + " | ".join(header) + " |", "|" + "-|" * len(header),
        *("| " + " | ".join([name, *(" / ".join(dict.fromkeys(cells.get(c, []))) or "-" for c in ("subjects", *methods))]) + " |"
          for name, cells in majors.items())])


def tuition_rows(fees: list[dict]) -> list[dict]:
    """Học phí của một trường từ tuition.json, kèm mức quy ra mỗi năm."""
    rows = []
    for fee in fees:
        low, high = fee["fee"] if isinstance(fee["fee"], list) else (fee["fee"], fee["fee"])
        stated = fee.get("per_year")  # Nguồn tự quy đổi thì dùng số của nguồn
        times = UNITS_PER_YEAR[fee["unit"]]
        rows.append({
            "program": fee["program"], "program_key": search_key(fee["program"]), "broad": fee.get("broad", False),
            "unit": fee["unit"], "min_fee": low, "max_fee": high, "year": fee.get("year"),
            "min_per_year": stated or round(low * times), "max_per_year": stated or round(high * times),
            "estimated": not stated and fee["unit"] != "năm", "note": fee.get("note", "")})
    return rows


def build_chunks(record: dict, majors: list[str]) -> list[dict]:
    """Các đoạn để tìm kiếm, mỗi đoạn chỉ nói về một trường thông tin; `section` là mục chứa nó."""
    general = build_sections(record)["thong_tin_chung"]
    parts = [("thong_tin_chung", ["thong_tin_chung"], "Thông tin chung", [general])]
    for key, label in ADMISSION_FIELDS.items():
        topics = ["tuyen_sinh", "nganh_dao_tao"] if key == "admission_majors" else ["tuyen_sinh"]
        parts.append(("tuyen_sinh", topics, label, split_chunks(clean(record.get(key, "")))))
    parts.append(("hoc_phi", ["hoc_phi"], "Học phí", split_chunks(clean(record.get("fee", "")))))
    parts.append(("diem_chuan", ["nganh_dao_tao"], "Các ngành", split_chunks("\n".join(majors), MAJOR_LIST_CHARS)))
    return [{"section": section, "topics": topics, "label": label, "content": content}
            for section, topics, label, contents in parts for content in contents]


def school_name(name: str) -> str:
    """Tên trường trên trang nguồn, viết theo cách của universities.json."""
    name = re.sub(r"^Trường (?=Đại học|Học viện|Sĩ quan|Cao đẳng)", "", re.sub(
        r"Đại Học|Học Viện|Sĩ Quan|Phân Hiệu", lambda m: m[0].capitalize(), name))
    return re.sub(r"\bTP ?HCM\b|(?<!\.)\bHCM\b", "TP.HCM", name)


def fee_rows(admission: dict) -> list[dict]:
    """Học phí từng ngành từ admissions.json, đồng mỗi năm."""
    levels = {(fee["min"], fee["max"]) for fee in admission["fees"]}
    # Trang nguồn gán mức trung bình cả trường cho từng ngành, kể cả y khoa
    same = "nguồn ghi một mức chung cho mọi ngành của trường" if len(levels) == 1 < len(admission["fees"]) and levels != {(0, 0)} else ""
    rows = [{"program": fee["program"], "unit": "năm", "year": admission["fees_year"],
             "fee": fee["min"] if fee["min"] == fee["max"] else [fee["min"], fee["max"]],
             "note": "; ".join(filter(None, [fee["group"], fee["note"], same]))} for fee in admission["fees"]]
    return tuition_rows(rows)


def fee_table(fees: list[dict]) -> str:
    """Học phí mỗi năm, các ngành cùng mức nằm chung một dòng."""
    groups: dict[tuple, list[str]] = {}
    for fee in fees:
        groups.setdefault((fee["min"], fee["max"], fee["group"], fee["note"]), []).append(fee["program"])
    return "\n".join([
        "| Đồng mỗi năm | Ngành | Ghi chú |", "|-|-|-|",
        *(f"| {' - '.join(dict.fromkeys(f'{n:,}'.replace(',', '.') for n in (low, high)))} | {'; '.join(dict.fromkeys(names))} | "
          f"{'; '.join(filter(None, [group, note]))} |" for (low, high, group, note), names in sorted(groups.items()))])


def major_table(majors: list[dict], year: int) -> str:
    """Năm nằm ngay ở tên cột: bảng bị trích riêng ra thì vẫn còn, và nó có thể khác năm của cả mục."""
    groups: dict[str, list[str]] = {}
    for m in majors:
        groups.setdefault(m["group"], []).append(
            f"| {m['code']} | {m['name']} | {m['quota'] or '-'} | {', '.join(m['subjects']) or '-'} |")
    header = f"| Mã ngành | Tên ngành | Chỉ tiêu {year} | Tổ hợp môn |\n|-|-|-|-|\n"
    return "\n\n".join((f"{group}:\n" if group else "") + header + "\n".join(rows) for group, rows in groups.items())


def admission_versions(code: str, name: str, provinces: list[str], admission: dict) -> list[dict]:
    """Các mục lấy từ admissions.json. `parts`: (nhãn, chủ đề, nội dung) của từng phần, để cắt đoạn tìm kiếm."""
    def version(section: str, year: int | None, url: str, parts: list[tuple[str, list[str], str]]) -> dict:
        parts = [part for part in parts if part[2]]
        content = "\n\n".join(f"{label}:\n{text}" for label, _, text in parts)
        return {"section": section, "content": content, "year": year, "url": url, "collected": SCORES_DATE, "parts": parts}

    facts = {"Tên trường": name, "Mã trường": code, "Tên viết tắt": admission["acronym"], "Tỉnh thành": ", ".join(provinces)}
    general = "\n".join([*(f"{label}: {value}" for label, value in facts.items() if value), clean(admission["intro"])])
    versions = [version("thong_tin_chung", None, admission["url"], [("Thông tin chung", ["thong_tin_chung"], general)])]

    articles = [(a["title"], ["tuyen_sinh"], clean(a["text"])) for a in admission["admission"]]
    majors = [(f"Các ngành tuyển sinh năm {admission['majors_year']}", ["tuyen_sinh", "nganh_dao_tao"],
               major_table(admission["majors"], admission["majors_year"]))] if admission["majors"] else []
    if articles or majors:
        # Bảng ngành đứng ngay sau tin mới nhất, để không bị cắt mất khi phần phương thức quá dài
        versions.append(version("tuyen_sinh", admission["admission_year"] or admission["majors_year"], admission["url"],
                                [*articles[:1], *majors, *articles[1:]]))

    summary, text = clean(admission["fee_summary"]), clean(admission["fee_text"])
    if admission["fees"]:
        year = admission["fees_year"]
        versions.append(version("hoc_phi", year, admission["fees_url"], [
            ("Học phí", ["hoc_phi"], summary),
            (f"Học phí từng ngành năm học {year}-{year + 1}, trang nguồn quy ra mỗi năm", ["hoc_phi"], fee_table(admission["fees"])),
            ("Thông tin học phí công bố trước đó", ["hoc_phi"], text)]))
    elif summary or text:
        versions.append(version("hoc_phi", newest_year(summary or text, SCORES_DATE.year), admission["url"], [
            ("Học phí", ["hoc_phi"], summary), ("Thông tin học phí", ["hoc_phi"], text)]))
    return versions


def record_versions(record: dict) -> list[dict]:
    """Các mục lấy từ universities.json."""
    parts: dict[str, list] = {}
    for chunk in build_chunks(record, []):
        parts.setdefault(chunk["section"], []).append((chunk["label"], chunk["topics"], chunk["content"]))
    return [{"section": section, "content": content, "year": newest_year(content, DATA_DATE.year), "url": DATA_URL,
             "collected": DATA_DATE, "parts": parts.get(section, [])}
            for section, content in build_sections(record).items()]


def is_outdated(version: dict, older: dict | None) -> bool:
    """Trang mới thu thập nhưng số liệu lại cũ hơn bản đang có, hoặc chỉ là bản không rõ năm."""
    return version["section"] != "thong_tin_chung" and older is not None and (version["year"] or 0) < (older["year"] or 1)


def _load(name: str):
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def load_records() -> list[dict]:
    """Mọi trường: các trường ở Hà Nội có sẵn, rồi tới trường chỉ có trên trang điểm chuẩn."""
    records = [*_load("universities.json"), *_load("extra.json")]
    aliases, admissions = _load("aliases.json"), _load("admissions.json")
    for record in records:
        old_code, name = record["universityCode"].strip(), record["name"].strip()
        code = SITE_CODES.get(name, old_code)
        more, admission = {**aliases.get(old_code, {}), **aliases.get(code, {})}, admissions.get(code)
        record.update({
            "universityCode": code, "name": name, "admission": admission, "is_listed": True,
            "acronym": more.get("acronym") or record["acronym"].strip() or (admission["acronym"] if admission else ""),
            # Trường đã đổi tên thì tên mới cũng nhận ra được
            "aliases": [*more.get("aliases", []), *([school_name(admission["name"])] if admission else [])]})
    known = {record["universityCode"] for record in records}
    records += [{"universityCode": code, "name": school_name(a["name"]), "admission": a, "is_listed": False,
                 "acronym": aliases.get(code, {}).get("acronym") or a["acronym"],
                 "aliases": aliases.get(code, {}).get("aliases", [])}
                for code, a in admissions.items() if code not in known]
    for record in records:
        places = PROVINCE_FIXES.get(record["universityCode"]) or (
            record["admission"] and record["admission"]["province"]) or record.get("city", "")
        found = [current_province(place.split(" - ")[-1]) for place in places.split(",") if place.strip()]
        record["provinces"] = [province for province in dict.fromkeys(found) if province]
    return records


async def import_universities() -> dict[str, int]:
    records, all_latest, all_tuition = load_records(), _load("scores.json"), _load("tuition.json")
    if unknown := all_tuition.keys() - {record["name"] for record in records}:
        raise ValueError(f"tuition.json có trường không tồn tại: {', '.join(sorted(unknown))}")
    universities, sections, scores, tuition, chunks = [], [], [], [], []
    for id, record in enumerate(records, start=1):
        code, name, admission = record["universityCode"], record["name"], record["admission"]
        universities.append({"id": id, **{key: record[key] for key in ("name", "acronym", "aliases", "provinces")}, "code": code})

        latest_page = all_latest.get(code, {"url": "", "tables": []})
        latest = latest_scores(latest_page["tables"])
        school_scores = [*latest, *parse_scores(record.get("majors", ""))]
        scores += [{"university_id": id, "province": campus_province(row["major"], row["note"]), **row} for row in school_scores]

        old_fees, new_fees = tuition_rows(all_tuition.get(name, [])), fee_rows(admission) if admission else []
        # Đã có học phí năm nay thì bỏ mức cũ, trừ các ngành được miễn vì trang mới không ghi
        tuition += [{"university_id": id, "province": campus_province(row["program"], row["note"]), **row}
                    for row in [*new_fees, *(fee for fee in old_fees if not new_fees or fee["max_fee"] == 0)]]

        versions = record_versions(record) if record["is_listed"] else []
        if admission:
            older = {version["section"]: version for version in versions}
            versions += [version for version in admission_versions(code, name, record["provinces"], admission)
                         if not is_outdated(version, older.get(version["section"]))]
        majors = list({row["major_key"]: row["major"] for row in school_scores}.values())
        major_names = [("Các ngành", ["nganh_dao_tao"], "\n".join(majors))]
        if latest:
            versions.append({"section": "diem_chuan", "content": latest_score_table(latest), "year": LATEST_SCORE_YEAR,
                             "url": latest_page["url"], "collected": SCORES_DATE, "parts": major_names})
        elif majors:
            next(v for v in versions if v["section"] == "diem_chuan")["parts"] = major_names

        newest = {version["section"]: version for version in versions}  # Bản mới nhất nằm sau nên được giữ lại
        for version in versions:
            parts = version.pop("parts")
            sections.append({"id": len(sections) + 1, "university_id": id, **version})
            if version is not newest[version["section"]]:
                parts = [part for part in parts if version["section"] in KEPT_SECTIONS or part[0] in KEPT_LABELS]
            for label, topics, text in parts:
                if version["section"] == "hoc_phi":
                    text = LAW_TITLE.sub("", text)
                limit = MAJOR_LIST_CHARS if version["section"] == "diem_chuan" else CHUNK_CHARS
                chunks += [{"section_id": len(sections), "topics": topics, "label": label, "content": content,
                            "terms": terms(content), "passage": passage(name, label, content)}
                           for content in split_chunks(text, limit)]

    await run_migrations()
    vectors = await repo.get_embeddings()
    new = list({chunk["passage"] for chunk in chunks} - vectors.keys())
    print(f"Tính embedding cho {len(new)}/{len(chunks)} đoạn", flush=True)
    vectors |= zip(new, await embed_passages(new)) if new else {}
    for chunk in chunks:
        chunk["embedding"] = vectors[chunk.pop("passage")]
    await repo.replace_all(universities, sections, scores, tuition, chunks)
    return {"trường": len(universities), "mục": len(sections), "điểm chuẩn": len(scores), "học phí": len(tuition),
            "đoạn": len(chunks)}


async def main() -> None:
    counts = await import_universities()
    await engine.dispose()
    print("Đã nạp " + ", ".join(f"{n} {what}" for what, n in counts.items()))


if __name__ == "__main__":
    asyncio.run(main())
