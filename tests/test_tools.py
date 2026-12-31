import json
import re
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import insert
from sqlalchemy import text as sql

from scripts.crawl_admissions import parse_admission, parse_tuition, to_text
from scripts.crawl_scores import parse_page
from uniadmission.cli.import_universities import (
    DATA_DIR, LAW_TITLE, admission_versions, build_chunks, build_sections, is_outdated, latest_score_table, latest_scores,
    load_records, parse_scores, school_name, tuition_rows)
from uniadmission.core.config import settings
from uniadmission.database.connection import session
from uniadmission.database.models import TuitionFee, University
from uniadmission.rag.chunking import split_chunks
from uniadmission.rag.text import clean, newest_year, terms
from uniadmission.tools import universities as tools
from uniadmission.tools import cache, web
from uniadmission.tools.base import RunContext, ToolError
from uniadmission.tools.excerpt import excerpt, excerpts
from uniadmission.tools.provinces import campus_province, current_province
from uniadmission.tools.schools import find_schools, resolve_school
from uniadmission.tools.universities import (
    UNITS_PER_YEAR, _fit, find_majors, find_tuition, lookup_universities, search_universities)

SCHOOLS = [
    University(id=1, code="QHI", acronym="UET", name="Đại học Công nghệ - Đại học Quốc gia Hà Nội", aliases=["đại học công nghệ"]),
    University(id=2, code="GTA", acronym="UTT", name="Đại học Công nghệ Giao thông Vận tải", aliases=[]),
    University(id=3, code="KTA", acronym="HAU", name="Đại học Kiến trúc Hà Nội", aliases=[]),
    University(id=4, code="ANH", acronym="PSA", name="Học viện An ninh nhân dân", aliases=[]),
    University(id=5, code="DLX", acronym="ULSA", name="Đại học Lao động Xã hội (Cơ sở Hà Nội)", aliases=[]),
    University(id=6, code="DLT", acronym="ULSA", name="Đại học Lao động Xã hội (Cơ sở Sơn Tây)", aliases=[]),
]
for _school in SCHOOLS:
    _school.provinces = ["Hà Nội"]
SCHOOLS += [
    University(id=7, code="KTS", acronym="UAH", name="Đại học Kiến Trúc TP.HCM", aliases=[], provinces=["TP. Hồ Chí Minh"]),
    University(id=8, code="KTD", acronym="DAU", name="Đại học Kiến Trúc Đà Nẵng", aliases=[], provinces=["Đà Nẵng"]),
    University(id=9, code="DKC", acronym="HUTECH", name="Đại học Công Nghệ TP.HCM", aliases=[], provinces=["TP. Hồ Chí Minh"]),
    University(id=10, code="QH", acronym="VNU", name="Đại học Quốc gia Hà Nội", aliases=[], provinces=["Hà Nội"]),
]


@pytest.mark.parametrize("text, expected", [
    ("điểm chuẩn uet 2025", [1]),
    ("Trường ĐH Công nghệ - ĐHQGHN", [1]),
    ("truong dai hoc cong nghe", [1, 9]),
    ("đại học công nghệ hà nội", [1]),  # Tỉnh viết sau tên quyết định trường nào
    ("đại học công nghệ TP. Hồ Chí Minh", [9]),
    ("dai hoc kien truc tphcm", [7]),
    ("ĐH Kiến trúc", [3, 7, 8]),
    ("Đại học Quốc gia TP.HCM", []),
    ("đại học công nghệ giao thông vận tải", [2]),
    ("so sánh HAU và UET", [3, 1]),
    ("ngành hậu cần, tiếng anh", []),
    ("học phí ULSA", [5, 6]),
    ("ngành CNTT có tốt không", []),
])
def test_find_schools(text, expected):
    assert [s.id for s in find_schools(text, SCHOOLS)] == expected


def test_resolve_by_admission_code():
    assert [s.id for s in resolve_school("anh", SCHOOLS)] == [4]


def context():
    return RunContext(pages_left=2)


async def test_lookup_universities(knowledge):
    ctx = context()
    text = await lookup_universities(schools=["UET"], sections=["diem_chuan", "hoc_phi"]).run(ctx)
    assert "Trí tuệ nhân tạo 27.1" in text and "40 triệu" in text and len(ctx.sources) == 3
    text = await lookup_universities(schools=["FTU"], sections=["hoc_phi"]).run(ctx)
    assert text == "Kho dữ liệu không có: Học phí - Đại học Ngoại thương." and len(ctx.sources) == 3
    text = await lookup_universities(schools=["UET", "Trường Ma", "FTU"], sections=["diem_chuan"]).run(ctx)
    assert "không có trường 'Trường Ma'" in text and "27.1" in text and "28.1" in text
    with pytest.raises(ToolError, match="không có trường"):
        await lookup_universities(schools=["Đại học Không Có"], sections=["hoc_phi"]).run(ctx)


async def test_newest_version_of_a_section_comes_first(knowledge):
    ctx = context()
    text = await lookup_universities(schools=["UET"], sections=["diem_chuan"]).run(ctx)
    assert [(s["title"].split("(")[1], s["url"]) for s in ctx.sources] == [
        ("số liệu năm 2026)", "https://nguon/2026"),
        ("nguồn không ghi năm, thu thập 08/2025)", "https://nguon/2025")]
    assert text.index("26.26") < text.index("27.1")


@pytest.mark.parametrize("args, expected", [
    ({"majors": ["Công nghệ thông tin"]}, [25]),  # Mặc định là năm mới nhất
    ({"majors": ["cong nghe thong tin"], "year": 2025}, [28.19]),
    ({"majors": ["công nghệ thông tin"], "method": "hsa"}, [94]),
    ({"majors": ["AI", "trí tuệ nhân tạo", "kế toán"]}, [26.26, 15]),  # Trường chưa có 2026 thì lấy 2024, xếp sau
    ({"max_score": 28.1}, [28.1, 26.26, 25, 15]),
    ({"min_score": 26}, [28.1, 26.26]),  # 34.5 là thang khác
    ({"min_score": 31}, [34.5]),
    ({"subjects": "a01"}, [34.5, 26.26, 25, 15]),  # Ngành không ghi tổ hợp vẫn được giữ
    ({"schools": ["UET"]}, [26.26, 25]),
    ({"majors": ["tin"]}, [25]),
    ({"majors": ["oan"]}, []),  # Chỉ khớp từ đầu một từ
    ({"max_score": 28.1, "provinces": ["Thừa Thiên Huế"]}, [15]),
])
async def test_find_majors(knowledge, args, expected):
    ctx = context()
    text = await find_majors(**args).run(ctx)
    rows = [line.split("|") for line in text.splitlines() if line.startswith(("| Đại", "| Cao"))]
    assert [float(row[7]) for row in rows] == expected
    assert len(ctx.sources) == bool(expected)


async def test_majors_hidden_by_the_score_filter_are_listed(knowledge):
    ctx = context()
    text = await find_majors(schools=["UET"], max_score=25).run(ctx)
    assert "| Công nghệ thông tin |" in text and "còn 1 ngành khớp: Trí tuệ nhân tạo 26.26." in text
    assert "Trí tuệ nhân tạo 26.26" in ctx.sources[0]["text"]  # Câu hỏi sau vẫn biết
    text = await find_majors(schools=["UET", "FTU"], max_score=20).run(context())
    assert "Không có ngành nào trong khoảng điểm này" in text and "Trí tuệ nhân tạo (UET) 26.26" in text
    # Không nêu trường thì đang tìm trường vừa sức, không cần kể
    assert "Ngoài khoảng điểm" not in await find_majors(majors=["trí tuệ", "thông tin"], max_score=25).run(context())


async def test_schools_without_a_major_are_named(knowledge):
    majors = ["công nghệ thông tin", "an toàn thông tin"]
    text = await find_majors(majors=majors, schools=["UET"]).run(context())
    assert "Đại học Quốc gia Hà Nội không có dòng nào khớp: an toàn thông tin." in text
    # Lọc điểm không làm một ngành thành không có
    text = await find_majors(majors=["trí tuệ nhân tạo", "công nghệ thông tin"], schools=["UET"], max_score=25).run(context())
    assert "không có dòng nào khớp" not in text
    text = await find_tuition(majors=majors, schools=["UET"]).run(context())
    assert "không có dòng nào khớp: an toàn thông tin." in text
    assert "không có dòng nào khớp" not in await find_tuition(majors=majors, schools=["UET"], max_fee=50).run(context())


@pytest.mark.parametrize("args, expected", [
    ({"max_fee": 0}, ["Miễn học phí"]),
    ({"max_fee": 17}, ["Miễn học phí", "500.000 đ/tín chỉ"]),  # 34 tín chỉ mỗi năm
    ({"min_fee": 24}, ["2.200.000 - 2.500.000 đ/tháng", "40.000.000 đ/năm"]),  # Khoảng có phần từ 24 triệu trở lên
    ({"min_fee": 41}, []),  # Mức của năm 2099 chưa áp dụng
    ({"schools": ["FTU"]}, ["2.200.000 - 2.500.000 đ/tháng"]),  # Chỉ năm học mới nhất
    ({"majors": ["cong nghe thong tin"]}, ["40.000.000 đ/năm"]),  # Có mức riêng thì không lấy mức chung
    ({"majors": ["trí tuệ nhân tạo", "AI"]}, ["500.000 đ/tín chỉ"]),  # Không có mức riêng thì lấy mức chung
    ({"majors": ["kinh tế đối ngoại"], "max_fee": 20}, []),
    ({"majors": ["kế toán"]}, []),  # Trường có ngành này không có mức chung
    ({"max_fee": 30, "provinces": ["Hà Nội"]}, ["500.000 đ/tín chỉ", "2.200.000 - 2.500.000 đ/tháng"]),
])
async def test_find_tuition(knowledge, args, expected):
    ctx = context()
    text = await find_tuition(**args).run(ctx)
    rows = [line.split(" | ") for line in text.splitlines() if line.startswith(("| Đại", "| Cao"))]
    assert [row[4] for row in rows] == expected
    assert len(ctx.sources) == bool(expected)


def test_tuition_per_year():
    rows = tuition_rows([
        {"program": "Luật", "unit": "tín chỉ", "fee": [300_000, 400_000]},
        {"program": "Luật", "unit": "tín chỉ", "fee": 400_000, "per_year": 13_900_000},
        {"program": "Luật", "unit": "khoá", "fee": 186_000_000}])
    assert [(r["min_per_year"], r["max_per_year"], r["estimated"]) for r in rows] == [
        (10_200_000, 13_600_000, True), (13_900_000, 13_900_000, False), (46_500_000, 46_500_000, True)]


def test_tuition_file_matches_its_source():
    """tuition.json được chép tay từ mục học phí: mọi số tiền và năm phải có trong nguồn."""
    def digits(value):
        return re.sub(r"\D", "", str(value)).strip("0")

    source = {r["name"].strip(): re.sub(r"https?://\S+", "", clean(r["fee"]))
              for r in json.loads((DATA_DIR / "universities.json").read_text(encoding="utf-8"))}
    for school, fees in json.loads((DATA_DIR / "tuition.json").read_text(encoding="utf-8")).items():
        numbers = {digits(n) for n in re.findall(r"\d[\d.,]*", source[school])} | {""}
        for fee, row in zip(fees, tuition_rows(fees), strict=True):
            assert fee.keys() <= {"program", "unit", "fee", "per_year", "year", "broad", "note"}, school
            assert {digits(row["min_fee"]), digits(row["max_fee"]), digits(fee.get("per_year", 0))} <= numbers, (school, fee)
            assert row["year"] is None or str(row["year"]) in source[school], (school, fee)
            assert row["unit"] in UNITS_PER_YEAR and row["min_fee"] <= row["max_fee"]
            assert row["max_fee"] == 0 or 1_000_000 <= row["min_per_year"] <= 250_000_000, (school, fee)


@pytest.mark.parametrize("queries, topic, first", [
    (["trí tuệ nhân tạo"], "nganh_dao_tao", "Đại học Công nghệ"),
    (["tri tue nhan tao"], "nganh_dao_tao", "Đại học Công nghệ"),  # Gõ không dấu
    (["không mất tiền", "miễn học phí"], "hoc_phi", "Cao đẳng X"),  # Chỉ một cách diễn đạt khớp
])
async def test_hybrid_search(knowledge, queries, topic, first):
    ctx = context()
    text = await search_universities(queries=queries, section=topic).run(ctx)
    names = [line for line in text.splitlines() if line.startswith("### ")]
    assert names[0].startswith(f"### {first}") and len(names) == 2  # Mỗi trường một kết quả
    assert len(ctx.sources) == 1


async def test_search_by_province(knowledge):
    text = await search_universities(queries=["học phí"], section="hoc_phi", provinces=["Huế"]).run(context())
    assert [line for line in text.splitlines() if line.startswith("### ")] == [
        "### Cao đẳng X - Huế (nguồn không ghi năm, thu thập 08/2025)"]
    with pytest.raises(ToolError, match="Không có tỉnh, thành phố 'Miền Tây'"):
        await search_universities(queries=["học phí"], section="hoc_phi", provinces=["Miền Tây"]).run(context())


async def test_name_shared_by_many_schools_is_rejected(monkeypatch):
    async def many():
        return [University(id=i, code="", acronym="", name=f"Đại học Luật {place}", aliases=[], provinces=[place])
                for i, place in enumerate(["Hà Nội", "Huế", "Đà Nẵng", "Cần Thơ"])]

    monkeypatch.setattr(tools.repo, "list_universities", many)
    with pytest.raises(ToolError, match="Có 4 trường tên 'Đại học Luật'"):
        await lookup_universities(schools=["Đại học Luật"], sections=["hoc_phi"]).run(context())
    assert [s.name for s in await tools._resolve("Đại học Luật Huế")] == ["Đại học Luật Huế"]


def test_long_sections_share_the_space():
    short, long = ("x" * 20, "u"), ("dòng\n" * 300, "https://nguon")
    first, second = excerpts([short, long], 500, "")
    assert first == short[0] and second.startswith("dòng\n" * 50) and len(first + second) <= 500
    assert second.endswith("đoạn ít liên quan; xem đủ tại https://nguon)")
    assert excerpts([short], 500, "") == [short[0]] and excerpts([], 500, "") == []


def test_excerpt_keeps_what_the_question_asks():
    """Phần cần tìm ở cuối một mục rất dài vẫn phải còn, kèm tên cột của bảng chứa nó."""
    rows = [f"| {i} | Ngành số {i} | {i} |" for i in range(300)]
    text = "\n".join([
        "Giới thiệu chung", "| Mã | Tên | Chỉ tiêu |", "|-|-|-|", *rows, "| 999 | Trí tuệ nhân tạo | 320 |", "",
        "| Khác | Bảng |", "|-|-|", *("| a | b |" for _ in range(100)),
        "Câu đầu. " * 200 + "Hồ sơ nộp trước 30/6. " + "Câu cuối. " * 200])
    for query, wanted in [("chỉ tiêu ngành tri tue nhan tao", "| 999 | Trí tuệ nhân tạo | 320 |"),
                          ("hạn nộp hồ sơ", "Hồ sơ nộp trước 30/6.")]:
        short = excerpt(text, 1000, query)
        assert wanted in short and len(short) <= 1000 and short.startswith("Giới thiệu chung")
        assert "| Mã | Tên | Chỉ tiêu |\n|-|-|-|" in short
    assert excerpt(text, len(text), "x") == text


async def test_results_fit_the_room_given_by_the_agent(knowledge):
    calls = [lookup_universities(schools=["UET", "FTU"], sections=["diem_chuan", "hoc_phi"]),
             find_majors(min_score=1), find_tuition(max_fee=1000),
             search_universities(queries=["học phí"], section="hoc_phi")]
    for call in calls:
        full = await call.run(context())
        call._max_chars = 1400
        assert len(await call.run(context())) <= 1400
        call._max_chars = 40_000
        assert await call.run(context()) == full
    call = find_majors(min_score=1)
    call._max_chars = tools.TABLE_ROOM + 200
    assert "dòng khác có điểm thấp hơn" in await call.run(context())


@pytest.mark.parametrize("name, expected", [
    ("Bình Dương", "TP. Hồ Chí Minh"), ("tp hcm", "TP. Hồ Chí Minh"), ("Thành phố Hồ Chí Minh", "TP. Hồ Chí Minh"),
    ("tỉnh Hải Dương", "Hải Phòng"), ("hue", "Huế"), ("Miền Tây", None)])
def test_current_province(name, expected):
    assert current_province(name) == expected


async def test_search_without_any_match_still_ranks(knowledge):
    assert "### " in await search_universities(queries=["zzz"], section="hoc_phi").run(context())


def test_terms():
    assert terms("Răng Hàm | IELTS 5.5") == sorted(
        ["răng", "hàm", "răng hàm", "rang", "ham", "rang ham", "ielts", "5.5", "ielts 5.5"])


@pytest.mark.parametrize("text, expected", [
    ("Học phí năm học 2024-2025, lộ trình 2026-2027", 2025),
    ("Theo Nghị định 86/2015/NĐ-CP ngày 02 tháng 10 năm 2015", None),
    ("Xét điểm thi năm 2020, xem https://a.vn/2024/x", 2020),
])
def test_newest_year(text, expected):
    assert newest_year(text, 2025) == expected


def test_clean_removes_markdown_and_source_links():
    assert clean("### **II. Các ngành tuyển sinh****STT** | **Ngành**\n---|---\n1 | [Luật](https://tuyensinhso.vn/a.html)\n"
                 "_*Xem thêm:  _[Tổ hợp](https://tuyensinhso.vn/b)") == "STT | Ngành\n---|---\n1 | Luật"
    assert clean("  * Xem [TẠI ĐÂY](https://hmu.edu.vn/_a__b.pdf)") == "Xem [TẠI ĐÂY](https://hmu.edu.vn/_a__b.pdf)"


def test_build_chunks_keeps_fields_apart():
    record = {"name": "Trường A", "method": "* Xét học bạ", "admission_majors": "Luật", "fee": "Miễn phí"}
    assert [(c["section"], c["topics"], c["label"], c["content"]) for c in build_chunks(record, ["Luật", "Kế toán"])] == [
        ("thong_tin_chung", ["thong_tin_chung"], "Thông tin chung", "Tên trường: Trường A"),
        ("tuyen_sinh", ["tuyen_sinh"], "Phương thức xét tuyển", "Xét học bạ"),
        ("tuyen_sinh", ["tuyen_sinh", "nganh_dao_tao"], "Các ngành tuyển sinh", "Luật"),
        ("hoc_phi", ["hoc_phi"], "Học phí", "Miễn phí"),
        ("diem_chuan", ["nganh_dao_tao"], "Các ngành", "Luật\nKế toán")]


async def test_web_search_ranks_and_reads_pages(monkeypatch, knowledge):
    results = [
        {"url": "https://ftu.edu.vn/a", "title": "Đại học Ngoại thương", "description": "học bổng"},
        {"url": "https://blog.example/b", "title": "Học bổng UET", "description": "học bổng"},
        {"url": "https://uet.vnu.edu.vn/c", "title": "Học bổng UET", "description": "học bổng"},
    ]
    real = httpx.AsyncClient

    def handler(request):
        if request.url.host == "api.search.brave.com":
            assert request.headers["X-Subscription-Token"] == "key"
            assert request.url.params["freshness"] == "py"
            return httpx.Response(200, json={"web": {"results": results}})
        if request.url.host == "blog.example":
            raise httpx.ConnectError("chết")
        html = "<html><body><article><p>" + "Nội dung học bổng dành cho sinh viên. " * 20 + \
               "</p><table><tr><th>Loại</th><th>Mức</th></tr><tr><td>Giỏi</td><td>10 triệu</td></tr></table></article></body></html>"
        return httpx.Response(200, html=html)

    monkeypatch.setattr(settings, "brave_api_key", "key")
    monkeypatch.setattr(web.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler)))
    ctx = context()
    text = await web.search_web(query="học bổng UET", prefer_official=True, published_within="year").run(ctx)
    assert [line for line in text.splitlines() if line.startswith("http")] == [
        "https://uet.vnu.edu.vn/c", "https://blog.example/b", "https://ftu.edu.vn/a"]
    assert ctx.sources == []  # Chỉ trang đã đọc mới là nguồn

    assert "10 triệu" in await web.read_page(url="https://uet.vnu.edu.vn/c").run(ctx)
    assert [s["url"] for s in ctx.sources] == ["https://uet.vnu.edu.vn/c"]
    with pytest.raises(ToolError, match="Không đọc được"):
        await web.read_page(url="https://blog.example/b").run(ctx)
    assert ctx.pages_left == 1  # Trang hỏng không tính
    await web.read_page(url="https://ftu.edu.vn/a").run(ctx)
    with pytest.raises(ToolError, match="hết số trang"):
        await web.read_page(url="https://ftu.edu.vn/a").run(ctx)


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data", "http://localhost:8000/admin", "file:///etc/passwd"])
async def test_only_search_results_can_be_read(monkeypatch, url):
    async def fetch(url):
        pytest.fail("không được tải trang")

    monkeypatch.setattr(web, "_fetch_page", fetch)
    with pytest.raises(ToolError, match="Chỉ đọc được URL"):
        await web.read_page(url=url).run(context())


def test_empty_sections_are_skipped():
    record = dict.fromkeys(["name", "universityCode", "acronym", "type", "address", "phone", "website", "city",
                            "method", "profile", "target", "region", "admission_majors"], "")
    sections = build_sections({
        **record, "name": "Trường A", "fee": "* _Đang cập nhật..._\n\n###", "majors": "Chưa có thông tin điểm chuẩn",
        "method": "Xét học bạ", "target": "* Đang cập nhật."})
    assert sections == {"thong_tin_chung": "Tên trường: Trường A", "tuyen_sinh": "Phương thức xét tuyển:\nXét học bạ"}
    assert clean("Học viên không phải đóng học phí.")


def test_table_header_is_repeated_in_each_chunk():
    table = "| Ngành | Điểm |\n|-|-|\n" + "\n".join(f"| Ngành số {i} | {i} |" for i in range(100))
    chunks = split_chunks(table, limit=300)
    assert len(chunks) > 3 and all(c.startswith("| Ngành | Điểm |\n| Ngành số") for c in chunks)
    assert sum(c.count("Ngành số") for c in chunks) == 100


def test_parse_scores():
    table = """| **Mã ngành** | **Tên ngành** | **2025** | **2024** | **2023** | **2022** | **2021** | **2020** |
 | -|-|-|-|-|-|-|- |
| CN1 | Công nghệ Thông tin | 28.19 | 27.8 | - | x | - | - |
| CN1 | Công nghệ Thông tin | 28.19 | - | - | - | - | - |
| 7860100|13A00|8 | Nghiệp vụ An ninh | - | - | - | 23.1 | 0.0 | 7860100 |"""
    assert [(row["major"], row["year"], row["score"]) for row in parse_scores(table)] == [
        ("Công nghệ Thông tin", 2025, 28.19), ("Công nghệ Thông tin", 2024, 27.8), ("Nghiệp vụ An ninh", 2022, 23.1)]
    assert parse_scores("Chưa có thông tin điểm chuẩn") == []


def test_latest_scores():
    def major(subjects, score, **extra):
        return {"Tên ngành": "CNTT", "Tổ hợp môn": subjects, "Điểm chuẩn": score, **extra}

    rows = latest_scores([
        {"method": "Điểm thi THPT", "year": 2026, "majors": [major("A00; A01", "25"), major("A01; X06", "25"), major("", "")]},
        {"method": "Điểm ĐGNL HSA", "year": 2026, "majors": [
            major("Q00", "25", **{"Điểm chuẩn ĐGNL HSA": "94", "Ghi chú": "NV1"})]},
        {"method": "Điểm học bạ", "year": 2024, "majors": [major("A00", "29")]},  # Trang nguồn còn hiện năm cũ
    ])
    assert [(r["method"], r["subjects"], r["score"]) for r in rows] == [
        ("Điểm thi THPT", "A00; A01; X06", 25), ("Điểm ĐGNL HSA", "Q00", 94)]
    assert latest_score_table(rows).splitlines()[-1] == "| CNTT | A00; A01; X06 | 25 | 94 (NV1) |"


def test_parse_score_page():
    page = """<h3>Điểm chuẩn theo phương thức Điểm thi THPT năm 2026</h3><div><table>
        <tr><th>Tên ngành</th><th>Tổ hợp môn</th><th>Điểm chuẩn</th></tr>
        <tr><td colspan=3>Tra cứu tại: quảng cáo</td></tr>
        <tr><td>CNTT</td><td>A00;  A01</td><td>25</td></tr></table></div><h3>Khác</h3><table><tr><td>x</td></tr></table>"""
    assert parse_page(page) == [{"method": "Điểm thi THPT", "year": 2026, "majors": [
        {"Tên ngành": "CNTT", "Tổ hợp môn": "A00; A01", "Điểm chuẩn": "25"}]}]


def next_page(data: dict, long_text: str = "") -> str:
    """Trang Next.js: dữ liệu nằm trong các lời gọi self.__next_f.push, chuỗi dài tách thành khối `T` riêng."""
    stream = f"1:I[\"mã nguồn\"]\n2:T{len(long_text.encode()):x},{long_text}3:{json.dumps(data, ensure_ascii=False)}\n"
    half = len(stream) // 2
    return "".join(f"<script>self.__next_f.push([1,{json.dumps(part)}])</script>" for part in (stream[:half], stream[half:]))


def test_parse_admission_page():
    def major(year, block, **extra):
        return {"year": year, "group_name": None, "code": "7480201", "display_code": None, "quota": None, "name": "CNTT ",
                "block": block, **extra}

    def method(year, **extra):
        empty = dict.fromkeys(["method_name", "description", "object", "quality", "condition", "regulations",
                               "admission_time", "other_infomation"])
        return {**empty, "year": year, "method": 1, "priority": 1, **extra}

    record = parse_admission(next_page({
        "school": {"name": "Trường  Đại Học A", "orther_name": "UA", "province_names": "Huế", "info_text": "<ul><li>Địa chỉ: X</li></ul>",
                   "description": None, "box_hocphi_content": "Dòng 1\nDòng 2", "cost_text": "<p>Cũ</p>"},
        "schoolInfo": {"year": 2027, "top_content": "$2"},
        "admissions": [method(2026, regulations="<p>Xét điểm</p>"), method(2025, regulations="năm cũ")],
        "schoolMajors": [major(2026, "A00; A01"), major(2026, "A01; D07", quota=50), major(2025, "C00")],
    }, long_text="<p>Dự kiến\nnăm 2027</p>"))
    assert record["name"] == "Trường Đại Học A" and record["intro"] == "- Địa chỉ: X"
    assert record["admission_year"] == 2026 and record["admission"] == [
        {"title": "Thông tin mới nhất (năm 2027)", "text": "Dự kiến\nnăm 2027"},
        {"title": "Phương thức Điểm thi THPT - 2026", "text": "Xét điểm"}]
    assert record["majors"] == [
        {"code": "7480201", "name": "CNTT", "group": "", "quota": 50, "subjects": ["A00", "A01", "D07"]}]
    assert (record["fee_summary"], record["fee_text"]) == ("Dòng 1\nDòng 2", "Cũ")


def test_parse_tuition_page():
    page = next_page({"initialResult": {"programs": [
        {"year": 2026, "name": "Luật", "groupName": "$undefined", "fees": [{"minCost": 20, "maxCost": 25, "notes": ["dự\nkiến"]}]},
        {"year": 2026, "name": "Y khoa", "fees": [{"minCost": None, "maxCost": None, "notes": []}]}]}})
    assert parse_tuition(page) == {"fees_year": 2026, "fees": [
        {"program": "Luật", "group": "", "min": 20, "max": 25, "note": "dự kiến"}]}


def test_html_to_text():
    assert to_text("<p>Mức&nbsp;thu</p><table><tr><th>Ngành</th><th>Phí</th></tr><tr><td>Luật</td><td>20</td></tr></table>"
                   "<p>Hết<br>.</p>") == "Mức thu\n| Ngành | Phí |\n|-|-|\n| Luật | 20 |\nHết\n."
    assert to_text(" ") == to_text(None) == ""


@pytest.mark.parametrize("name, expected", [
    ("Trường Đại Học Y Dược TPHCM", "Đại học Y Dược TP.HCM"), ("Trường Du Lịch - Đại Học Huế", "Trường Du Lịch - Đại học Huế"),
    ("Học Viện Hải Quân", "Học viện Hải Quân")])
def test_school_name(name, expected):
    assert school_name(name) == expected


def test_admission_versions():
    admission = {
        "acronym": "UA", "url": "u", "intro": "Giới thiệu", "admission_year": 2026, "majors_year": 2026,
        "admission": [{"title": "Tin mới", "text": "a"}, {"title": "Phương thức", "text": "b"}],
        "majors": [{"code": "1", "name": "Luật", "group": "", "quota": None, "subjects": ["C00"]}],
        "fee_summary": "", "fee_text": "Năm 2023 thu 10 triệu", "fees_url": "", "fees_year": None, "fees": []}
    general, plan, fee = admission_versions("DHA", "Trường A", ["Huế"], admission)
    assert "Tỉnh thành: Huế" in general["content"] and general["year"] is None
    assert [label for label, _, _ in plan["parts"]] == ["Tin mới", "Các ngành tuyển sinh năm 2026", "Phương thức"]
    assert "| 1 | Luật | - | C00 |" in plan["content"] and "| Chỉ tiêu 2026 |" in plan["content"]
    assert fee["year"] == 2023 and is_outdated(fee, {"year": 2025}) and not is_outdated(fee, {"year": 2023})
    assert not is_outdated(fee, None)

    fees = [{"program": p, "group": "", "min": 20_000_000, "max": 20_000_000, "note": ""} for p in ("Luật", "Kế toán")]
    fee = admission_versions("DHA", "Trường A", ["Huế"], {**admission, "fees": fees, "fees_year": 2026})[2]
    assert fee["year"] == 2026 and "| 20.000.000 | Luật; Kế toán |  |" in fee["content"]


def test_crawled_records():
    """Dữ liệu thật: mã và tên không trùng, mọi trường đại học có tỉnh, học phí trong khoảng hợp lý (0 là được miễn)."""
    records = load_records()
    names, codes = [r["name"] for r in records], [r["universityCode"] for r in records if r["universityCode"]]
    assert len(set(names)) == len(names) > 350 and len(set(codes)) == len(codes)
    assert [r["name"] for r in records if not r["provinces"]] == ["Cao đẳng FPT Polytechnic"]  # Nhiều cơ sở, nguồn ghi "Toàn quốc"
    by_code = {r["universityCode"]: r for r in records}
    assert "Pháo binh" in by_code["PBH"]["name"] and "Lục Quân 2" in by_code["LBH"]["name"]
    for record in records:
        for fee in (record["admission"] or {}).get("fees", []):
            assert fee["min"] <= fee["max"] <= 300_000_000 and (fee["min"] == 0 or fee["min"] >= 5_000_000), (record["name"], fee)


def test_law_titles_are_not_indexed():
    text = ("Theo Nghị định 238/2025/NĐ-CP quy định về chính sách học phí, miễn, giảm, hỗ trợ học phí và giá dịch vụ trong "
            "lĩnh vực giáo dục, đào tạo. Trường miễn học phí cho sinh viên sư phạm.")
    assert LAW_TITLE.sub("", text) == "Theo Nghị định 238/2025/NĐ-CP . Trường miễn học phí cho sinh viên sư phạm."


async def test_compared_schools_are_never_silently_missing(knowledge):
    text = await find_majors(schools=["UET", "FTU", "Trường Ma"], majors=["công nghệ thông tin"]).run(context())
    assert "| 25 |" in text and "Không có dòng nào khớp của: Đại học Ngoại thương." in text
    assert "không có trường 'Trường Ma'" in text
    text = await find_tuition(schools=["UET", "FTU"]).run(context())
    assert "UET" in text and "FTU" in text and "Không có dòng nào khớp" not in text


def test_rows_are_shared_between_compared_schools():
    rows = [("A", f"a{i}") for i in range(5)] + [("B", "b0"), ("C", "c0"), ("C", "c1")]

    def shown(*args, share):
        return [row[1] for row in _fit(rows, *args, share=share)]

    assert shown(4, 1000, share=True) == ["a0", "a1", "b0", "c0"]
    assert shown(50, 33, share=True) == ["a0", "b0", "c0"]  # "| A | a0 |" và ký tự xuống dòng: 11 ký tự mỗi dòng
    assert shown(4, 1000, share=False) == ["a0", "a1", "a2", "a3"]


def test_repeated_columns_are_written_once():
    columns, rows = ["Trường", "Ngành", "Năm", "Ghi chú"], [("UET", f"n{i}", "2026", "") for i in range(4)]
    assert tools._table(columns, rows).splitlines() == [
        "Chung cho mọi dòng: Trường: UET | Năm: 2026", "| Ngành |", "|-|", "| n0 |", "| n1 |", "| n2 |", "| n3 |"]
    assert tools._table(columns, rows[:3]).splitlines()[0] == "| Trường | Ngành | Năm | Ghi chú |"
    rows[3] = ("FTU", "n3", "2025", "x")
    assert tools._table(columns, rows).splitlines()[2:] == [f"| {' | '.join(row)} |" for row in rows]


def test_table_keeps_its_title():
    rows = "\n".join(f"| Ngành số {i} | {i} |" for i in range(200))
    text = (f"Giới thiệu\n\nCác ngành năm 2027:\n| Ngành | Chỉ tiêu |\n|-|-|\n{rows}\n\nCác ngành năm 2026:\n\n"
            f"| Ngành | Chỉ tiêu |\n|-|-|\n{rows}\n| Thú y | 77 |")
    short = excerpt(text, 600, "thú y")
    assert len(short) <= 600 and short.count("Các ngành năm 2026:") == 1
    assert short.index("Các ngành năm 2026:") < short.index("| Thú y | 77 |")


async def test_focus_shortens_a_long_section(knowledge, monkeypatch):
    async def long_section(university_id, section):
        rows = "\n".join(f"| Ngành số {i} | {i} |" for i in range(1000))
        return [SimpleNamespace(year=2026, collected=date(2026, 12, 1), url="https://nguon",
                                content=f"| Ngành | Chỉ tiêu |\n|-|-|\n{rows}\n| Thú y | 77 |")]

    monkeypatch.setattr(tools.repo, "get_sections", long_section)
    args = {"schools": ["UET"], "sections": ["tuyen_sinh"]}
    short = await lookup_universities(**args, focus=["thú y"]).run(context())
    assert len(short) <= tools.FOCUS_CHARS and "| Thú y | 77 |" in short and tools.FOCUSED_HINT in short
    whole = await lookup_universities(**args).run(context())
    assert "| Ngành số 999 | 999 |" in whole and len(whole) > 4 * len(short)


async def test_web_results_are_reused_until_they_expire(fake_web, knowledge, monkeypatch):
    good, bad = "https://uet.vnu.edu.vn/hb", "https://chet.example/x"

    async def look(query):
        ctx = context()
        found = await web.search_web(query=query).run(ctx)
        page = await web.read_page(url=good).run(ctx)
        with pytest.raises(ToolError):
            await web.read_page(url=bad).run(ctx)
        assert [s["url"] for s in ctx.sources] == [good]  # Lấy từ bộ nhớ tạm vẫn phải ghi nguồn
        return found, page

    first = await look("học bổng UET")
    assert await look(" Học bổng  uet") == first
    assert fake_web == ["học bổng UET", good, bad, bad]  # Trang hỏng thì lần sau thử lại
    await web.search_web(query="học bổng UET", published_within="year").run(context())
    assert len(fake_web) == 5  # Giới hạn thời gian đăng khác là lần tìm khác

    now = web.time.monotonic()
    monkeypatch.setattr(cache.time, "monotonic", lambda: now + web.CACHE_SECONDS + 60)
    await look("học bổng UET")
    assert len(fake_web) == 8


def test_cache_drops_the_least_recently_used():
    items = cache.TTLCache(60, 2)
    items.put("a", 1)
    items.put("b", 2)
    assert items.get("a") == 1
    items.put("c", 3)
    assert [items.get(k) for k in "abc"] == [1, None, 3]


@pytest.mark.parametrize("texts, expected", [
    (("Kế toán (CS Hưng Yên)", "C. Cơ sở Hưng Yên"), "Hưng Yên"),
    (("Kinh tế", "V. Phân hiệu Đà Nẵng"), "Đà Nẵng"),
    (("Hải quan", "B. Cơ sở TP HCM"), "TP. Hồ Chí Minh"),
    (("Giáo dục mầm non", "2. Đào tạo tại tỉnh Long An"), "Tây Ninh"),
    (("Kiến trúc (CS: Đà Lạt)", ""), "Lâm Đồng"),
    (("Kỹ thuật cơ sở hạ tầng", "A. Cơ sở chính"), ""),
    (("Quản trị kinh doanh (liên kết Đại học Hà Nội)", ""), ""),  # Tên tỉnh không chỉ nơi học
])
def test_campus_province(texts, expected):
    assert campus_province(*texts) == expected


async def test_programs_are_filtered_by_their_own_campus(knowledge):
    async with session() as db:
        for table, name in (("tuition_fees", "program"), ("admission_scores", "major")):
            await db.execute(sql(f"UPDATE {table} SET province = 'Hưng Yên' WHERE {name} ILIKE 'Công nghệ thông tin'"))
    for tool in (find_tuition, find_majors):
        async def names(place):
            text = await tool(schools=["UET"], provinces=[place]).run(context())
            return "Công nghệ thông tin" in text
        assert (await names("Hà Nội"), await names("Hưng Yên")) == (False, True)


def test_hidden_rows_are_sampled_evenly():
    names = [str(i) for i in range(100)]
    assert "5; 15; 25" in tools._rest(names, 40_000) and "95." in tools._rest(names, 40_000)
    assert tools._rest(names[:2], 40_000).endswith("0; 1.") and tools._rest([], 40_000) == tools._rest(names, 1_400) == ""


async def test_every_line_of_a_long_page_can_be_read(fake_web, monkeypatch):
    """Phần trích bỏ gì cũng được, miễn là đọc tiếp được: không phụ thuộc trang viết tắt hay trình bày thế nào."""
    rows = [f"| {i} | TS. Người thứ {i} | Giảng viên |" for i in range(150)]
    page = "\n".join(["Giới thiệu", *("Viện có bao nhiêu tiến sĩ là câu hay gặp." for _ in range(150)),
                      "Đội ngũ cán bộ", "| STT | Họ tên | Chức danh |", "|-|-|-|", *rows])

    async def fetch(url):
        return web.Page(page)

    monkeypatch.setattr(web, "_fetch_page", fetch)
    ctx = context()
    ctx.pages_left = 20
    ctx.web_results = {u: {"url": u, "title": "Viện"} for u in ("https://a.example/", "https://b.example/")}

    async def read(url):
        tool = web.read_page(url=url)
        tool._max_chars = 6_000
        text = await tool.run(ctx)
        assert len(text) <= 6_000
        return text

    first = await read("https://a.example/")
    assert await read("https://b.example/") == first  # Cùng nội dung thì cùng mã
    codes = [line.split(": ")[0] for line in first.splitlines() if line.startswith("trang-")]
    assert "Đội ngũ cán bộ" in first
    parts = [await read(code) for code in codes]
    assert all(any(row in part for part in parts) for row in rows) and not any("lược bớt" in part for part in parts)
    assert {s["url"] for s in ctx.sources} == {"https://a.example/", "https://b.example/"}  # Nguồn là trang thật


async def test_every_program_is_named_when_there_is_room(knowledge, monkeypatch):
    names = [f"Ngành {i}" for i in range(30)]
    row = tuition_rows([{"program": "x", "unit": "năm", "fee": 22_000_000, "year": 2026}])[0]
    async with session() as db:
        await db.execute(insert(TuitionFee), [{"university_id": 1, **row, "program": n, "program_key": n.lower()} for n in names])
    call = find_tuition(schools=["UET"])
    full = await call.run(context())
    assert all(f"{n};" in full or f"{n} |" in full for n in names) and "chưa kể tên" not in full
    monkeypatch.setattr(tools, "PROGRAMS_ROOM", 300)  # Hết chỗ thì bớt tên, nhưng phải nói rõ và không bỏ dòng nào
    short = await call.run(context())
    assert "và 24 ngành khác chưa kể tên" in short and "đừng đoán" in short
    assert short.count("| Đại học") == full.count("| Đại học")


async def test_sections_of_different_years_are_flagged(knowledge):
    async with session() as db:
        await db.execute(sql("UPDATE university_sections SET year = 2025 WHERE university_id = 2"))
    text = await lookup_universities(schools=["UET", "FTU"], sections=["diem_chuan"]).run(context())
    assert "không cùng năm" in text and "UET: 2026; FTU: 2025." in text
    assert "không cùng năm" not in await lookup_universities(schools=["UET"], sections=["diem_chuan"]).run(context())


async def test_hidden_rows_keep_their_year(knowledge, monkeypatch):
    monkeypatch.setattr(tools, "MAX_SCORE_ROWS", 1)
    monkeypatch.setattr(tools, "MAX_TUITION_ROWS", 1)
    text = await find_majors(min_score=1).run(context())
    assert text.split("phần đó: ")[1].startswith("Trí tuệ nhân tạo (UET) 26.26 năm 2026; ") and "(Cao đẳng X) 15 năm 2024." in text
    assert "(FTU) ≈ 22 - 25 triệu năm học 2025-2026; " in await find_tuition(max_fee=1000).run(context())


@pytest.mark.parametrize("failures, calls, works", [
    ([httpx.ReadTimeout("chậm")], 2, True), ([httpx.Response(503)], 2, True), ([httpx.Response(429)], 2, True),
    ([httpx.ReadTimeout("chậm")] * 2, 2, False), ([httpx.Response(422)], 1, False),
])
async def test_search_is_retried_once_when_the_failure_may_pass(monkeypatch, failures, calls, works):
    replies, seen = [*failures, httpx.Response(200, json={"web": {"results": [{"url": "https://a.vn", "title": "A"}]}})], []

    def handler(request):
        seen.append(request)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(web, "BRAVE_INTERVAL", 0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        if works:
            assert len(await web._brave_search(client, "x", "any")) == 1
        else:
            with pytest.raises(httpx.HTTPError):
                await web._brave_search(client, "x", "any")
    assert len(seen) == calls


@pytest.mark.parametrize("sections, web_tasks, suggested", [
    (["hoc_phi"], 1, True), (["tuyen_sinh"], 1, True),  # Không ghi năm; không có trong kho
    (["diem_chuan"], 1, False), (["hoc_phi"], 0, False),  # Đã có số mới; không tìm được web
])
async def test_lookup_suggests_the_web_when_data_may_not_be_enough(knowledge, sections, web_tasks, suggested):
    text = await tools.lookup_universities(schools=["UET"], sections=sections).run(RunContext(web_tasks_left=web_tasks))
    assert (tools.SEARCH_WEB in text) == suggested
