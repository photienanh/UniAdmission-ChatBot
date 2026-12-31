"""Các tool tra cứu kho dữ liệu về các trường trong PostgreSQL."""

from collections import Counter
from datetime import date
from typing import Literal, Sequence, Sized

from pydantic import Field

from uniadmission.core.types import Source
from uniadmission.database.models import AdmissionScore, TuitionFee, University
from uniadmission.database.repositories import universities as repo
from uniadmission.rag.search import search
from uniadmission.rag.text import search_key
from uniadmission.tools.base import RunContext, Tool, ToolError
from uniadmission.tools.excerpt import SHORTENED, excerpts, rows_that_fit
from uniadmission.tools.provinces import current_province
from uniadmission.tools.schools import resolve_school

Section = Literal["thong_tin_chung", "hoc_phi", "diem_chuan", "tuyen_sinh"]
SECTION_TITLES: dict[str, str] = {
    "thong_tin_chung": "Thông tin chung",
    "hoc_phi": "Học phí",
    "diem_chuan": "Điểm chuẩn",
    "tuyen_sinh": "Thông tin tuyển sinh",
}
TOPICS = {**{key: title.lower() for key, title in SECTION_TITLES.items()}, "nganh_dao_tao": "ngành đào tạo"}
SECTION_HELP = (
    "thong_tin_chung: địa chỉ, liên hệ; hoc_phi: học phí; diem_chuan: các ngành và điểm chuẩn mọi phương thức; "
    "tuyen_sinh: phương thức, hồ sơ, đối tượng, chỉ tiêu")

# Các ngày này cho agent biết dữ liệu cũ đến đâu; sửa lại mỗi khi crawl.
DATA_URL = "https://hoctap.coccoc.com/tim-truong-dh-cd"
DATA_DATE = date(2025, 8, 1)  # universities.json: các trường ở Hà Nội, điểm chuẩn tới 2025
SCORES_URL = "https://diemthi.tuyensinh247.com/diem-chuan.html"
TUITION_URL = "https://diemthi.tuyensinh247.com/hoc-phi-dh.html"
SCORES_DATE = date(2026, 12, 29)  # scores.json và admissions.json: các trường cả nước
LATEST_SCORE_YEAR = 2026

# Tên phương thức trên trang nguồn
METHODS: dict[str, str] = {
    "thpt": "Điểm thi THPT",
    "hoc_ba": "Điểm học bạ",
    "hsa": "Điểm ĐGNL HSA",
    "tsa": "Điểm ĐGTD TSA",
    "vact": "Điểm ĐGNL V-ACT",
    "spt": "Điểm ĐGNL SPT",
    "vsat": "Điểm Đánh giá đầu vào V-SAT",
    "hsca": "Điểm ĐGNL H-SCA",
    "qda": "Điểm ĐGNL QDA",
    "ccqt": "Chứng chỉ quốc tế",
    "ket_hop": "Điểm xét tuyển kết hợp",
}
MAX_RESULTS = 25
MAX_SCHOOLS = 15
MAX_SAME_NAME = 3  # Một tên khớp nhiều trường hơn thì agent phải nói rõ trường nào
MAX_SCHOOLS_WITH_HISTORY = 2  # Nhiều trường hơn thì chỉ đưa số liệu mới nhất cho đỡ dài
MAX_LOOKUP_CHARS = 36_000
FOCUS_CHARS = 5_000  # Mỗi mục khi agent đã nói rõ cần phần nào; bỏ focus thì vẫn xem được trọn mục
FOCUS_HINT = (
    "Có mục bị lược bớt. Nếu thiếu phần cần dùng, gọi lại với focus là từ khoá của phần đó. "
    "Đừng suy ra cao nhất, thấp nhất hay danh sách đầy đủ từ mục bị lược; điểm chuẩn thì dùng find_majors, đã xếp từ cao xuống.")
FOCUSED_HINT = (
    "Mục có ghi 'Đã lược bớt' vẫn giữ các phần khớp với focus, mục khác là trọn vẹn: đủ ý thì trả lời luôn. "
    "Cần cả danh sách, hoặc cao nhất, thấp nhất trong mục bị lược thì gọi lại, bỏ trống focus.")
MAX_SCORE_ROWS = 50
MIN_COMPACT_ROWS = 4  # Bảng ngắn hơn thì tách cột chung ra không đỡ được bao nhiêu
TABLE_ROOM = 1_000  # Tên cột và lời giải thích đi kèm bảng
MAX_30_SCALE = 30
MAX_REST = 10  # Số dòng đại diện cho phần không hiện ra
REST_ROOM = 1_500  # Độ dài tối đa của các dòng đó; chỗ chung ít hơn 10 lần thì bỏ, để dành cho bảng
MAX_OUTSIDE = 10  # Số ngành ngoài khoảng điểm đã lọc được kể ra
MAX_CHECKED_SCHOOLS = 5  # Hỏi nhiều trường hơn thì không kể từng ngành mà mỗi trường không có

# Quy học phí ra mỗi năm. 34 tín chỉ là mức trung bình của các trường ghi cả giá tín chỉ lẫn học phí cả năm
UNITS_PER_YEAR: dict[str, float] = {"năm": 1, "học kỳ": 2, "tháng": 10, "tín chỉ": 34, "khoá": 1 / 4}
MILLION = 1_000_000
MAX_TUITION_ROWS = 60
PROGRAMS_PER_ROW = (1_000, 12, 6)  # Kể đủ tên ngành nếu vừa chỗ, không thì bớt dần
PROGRAMS_ROOM = 20_000  # Bảng dài hơn mức này thì bớt tên ngành
MORE_PROGRAMS = "ngành khác chưa kể tên"


def _age(year: int | None, collected: date) -> str:
    return f"số liệu năm {year}" if year else f"nguồn không ghi năm, thu thập {collected:%m/%Y}"


def _source(title: str, text: str, url: str) -> Source:
    description = text[:200] + "..." if len(text) > 200 else text
    return {"url": url, "title": title, "description": description, "text": text}


def _as_text(sources: list[Source]) -> str:
    return "\n\n---\n\n".join(f"## {s['title']}\n{s['text']}" for s in sources)


async def _resolve(name: str) -> list[University]:
    found = resolve_school(name, await repo.list_universities())
    if not found:
        raise ToolError(
            f"Kho dữ liệu không có trường '{name}'. "
            "Thử tên đầy đủ hoặc tên viết tắt khác, nếu vẫn không có thì tìm trên web.")
    if len(found) > MAX_SAME_NAME:
        raise ToolError(f"Có {len(found)} trường tên '{name}': {'; '.join(s.name for s in found)}. "
                        "Hãy gọi lại với tên đầy đủ của trường cần tìm.")
    return found


async def _resolve_all(names: list[str]) -> tuple[dict[int, University], list[str]]:
    """Các trường tìm được theo id, và lời giải thích cho những tên không tìm được."""
    schools, notes = {}, []
    for name in names:
        try:
            schools.update({s.id: s for s in await _resolve(name)})
        except ToolError as exc:
            notes.append(str(exc))
    if names and not schools:
        raise ToolError("\n".join(notes))
    return schools, notes


def _without_rows(schools: dict[int, University], rows: list) -> list[str]:
    """Nói rõ trường nào không có dòng nào trong bảng, để agent không bỏ sót trường được hỏi."""
    missing = schools.keys() - {school.id for school, _ in rows}
    return [f"Không có dòng nào khớp của: {'; '.join(schools[i].name for i in sorted(missing))}."] if missing else []


def _without_majors(schools: dict[int, University], majors: list[str], rows: list[tuple[University, str]]) -> list[str]:
    """Nói rõ trường nào không có ngành nào, để agent không lấy số của ngành khác thay vào. `rows`: trường, tên ngành."""
    if len(majors) < 2 or len(schools) > MAX_CHECKED_SCHOOLS:
        return []
    notes = []
    for school in schools.values():
        keys = [f" {search_key(major)}" for owner, major in rows if owner.id == school.id]
        missing = [m for m in majors if not any(f" {search_key(m)}" in key for key in keys)]
        if keys and missing:
            notes.append(f"{school.name} không có dòng nào khớp: {', '.join(missing)}.")
    return notes


def _fit(rows: list[Sequence[str]], max_rows: int, limit: int, share: bool) -> list[Sequence[str]]:
    """Các dòng đầu của bảng (ô đầu là tên trường) mà vừa `max_rows` và `limit` ký tự, giữ thứ tự gốc.

    `share`: lần lượt mỗi trường một dòng, để trường điểm cao hay học phí rẻ không chiếm hết chỗ của trường khác.
    """
    order = list(range(len(rows)))
    if share:
        seen: Counter[str] = Counter()
        turns = []
        for name, *_ in rows:
            turns.append(seen[name])
            seen[name] += 1
        order.sort(key=turns.__getitem__)
    order = order[:max_rows]
    count = len(rows_that_fit([_row(rows[i]) for i in order], limit))
    return [rows[i] for i in sorted(order[:count])]


def _row(cells: Sequence[str]) -> str:
    return f"| {' | '.join(cells)} |"


def _table(columns: Sequence[str], rows: list[Sequence[str]]) -> str:
    """Bảng Markdown. Cột có cùng một giá trị ở mọi dòng chỉ được ghi một lần phía trên, cột trống thì bỏ."""
    shared = {}
    if len(rows) >= MIN_COMPACT_ROWS:
        shared = {i: rows[0][i] for i in range(len(columns)) if len({row[i] for row in rows}) == 1}
    left = [i for i in range(len(columns)) if i not in shared]
    common = " | ".join(f"{columns[i]}: {value}" for i, value in shared.items() if value not in ("", "-"))
    return "\n".join([
        *([f"Chung cho mọi dòng: {common}"] if common else []),
        _row([columns[i] for i in left]), "|" + "-|" * len(left), *(_row([row[i] for i in left]) for row in rows)])


def _hidden(rows: Sized, shown: Sized) -> str:
    return f"\n\n{SHORTENED}{len(rows) - len(shown)} dòng)" if len(rows) > len(shown) else ""


def _provinces(names: list[str]) -> list[str]:
    found = {name: current_province(name) for name in names}
    if unknown := [name for name, province in found.items() if province is None]:
        raise ToolError(f"Không có tỉnh, thành phố '{', '.join(unknown)}'. Vùng miền thì liệt kê từng tỉnh.")
    return list(dict.fromkeys(found.values()))


def _place(school: University, row: AdmissionScore | TuitionFee) -> str:
    return row.province or ", ".join(school.provinces) or "-"


def _rest(names: list[str], limit: int) -> str:
    """Vài dòng trải đều phần không hiện ra: bảng đã sắp xếp nên phần hiện ra chỉ là một đầu, không đại diện cho cả danh sách."""
    if not names or limit < 10 * REST_ROOM:
        return ""
    count = min(MAX_REST, len(names))
    picked = [names[(2 * i + 1) * len(names) // (2 * count)] for i in range(count)]
    return f" Ví dụ trải đều trong phần đó: {'; '.join(picked)}."


# Đặt cạnh dữ liệu vì model nhỏ hay quên quy tắc nằm xa trong system prompt
SEARCH_WEB = ("Mục không có hoặc không ghi năm có thể đã cũ; kho cũng không có lãnh đạo, giảng viên, môn học, tin mới. Câu hỏi chưa được "
              "trả lời ở trên, hoặc hỏi về tình hình hiện nay, thì gọi research_web trước khi trả lời, đừng nói là không có thông tin.")


SCHOOLS = Field([], max_length=MAX_SCHOOLS, description=(
    "Tên hoặc tên viết tắt của mọi trường cần xem, so sánh. Bỏ trống để xét mọi trường"))
PROVINCES = Field([], max_length=34, description=(
    "Chỉ xét trường ở các tỉnh, thành phố này, tên cũ hay mới đều được. Người dùng nêu nơi học thì phải điền; "
    "vùng miền thì liệt kê các tỉnh. Bỏ trống để xét cả nước"))


class lookup_universities(Tool):
    """Xem trọn từng mục thông tin của một hoặc nhiều trường đại học trên cả nước, cao đẳng ở Hà Nội."""

    schools: list[str] = Field(
        min_length=1, max_length=MAX_SCHOOLS, description="Tên hoặc tên viết tắt của từng trường, ví dụ UET")
    sections: list[Section] = Field(min_length=1, description=SECTION_HELP)
    focus: list[str] = Field([], max_length=8, description=(
        "Từ khoá của phần cần xem, ví dụ tên ngành, 'chỉ tiêu', 'hồ sơ': mục dài chỉ còn các phần liên quan. "
        "Cần xem trọn mục, đếm hay liệt kê hết thì bỏ trống"))

    @property
    def label(self) -> str:
        return f"Xem {', '.join(SECTION_TITLES[s].lower() for s in self.sections)} của {', '.join(self.schools)}"

    async def run(self, ctx: RunContext) -> str:
        schools, notes = await _resolve_all(self.schools)
        found, missing, undated = [], [], False
        years: dict[str, dict[int, list[str]]] = {}  # Mục → năm của bản mới nhất → các trường
        for school in schools.values():
            for section in dict.fromkeys(self.sections):
                title = f"{SECTION_TITLES[section]} - {school.name}"
                versions = await repo.get_sections(school.id, section)
                up_to_date = section in ("hoc_phi", "tuyen_sinh") and versions and (versions[0].year or 0) >= LATEST_SCORE_YEAR
                if len(schools) > MAX_SCHOOLS_WITH_HISTORY or up_to_date:
                    versions = versions[:1]
                found += [(f"{title} ({_age(v.year, v.collected)})", v.content, v.url) for v in versions]
                if not versions:
                    missing.append(title)
                elif versions[0].year:
                    years.setdefault(section, {}).setdefault(versions[0].year, []).append(school.acronym or school.name)
                else:
                    undated = True
        notes += [f"{SECTION_TITLES[section]} của các trường không cùng năm, khi so sánh phải ghi năm cạnh từng số: "
                  + "; ".join(f"{', '.join(names)}: {year}" for year, names in by_year.items()) + "."
                  for section, by_year in years.items() if len(by_year) > 1]
        notes += [f"Kho dữ liệu không có: {title}." for title in missing]
        if ctx.web_tasks_left > 0 and (missing or undated):
            notes.append(SEARCH_WEB)
        hint = FOCUSED_HINT if self.focus else FOCUS_HINT
        most = min(MAX_LOOKUP_CHARS, FOCUS_CHARS * len(found)) if self.focus and found else MAX_LOOKUP_CHARS
        room = min(self._max_chars, most) - len(hint) - sum(len(n) + 2 for n in notes)
        texts = excerpts([(content, url) for _, content, url in found], room - sum(len(f[0]) + 11 for f in found),
                         " ".join(self.focus) or ctx.question)
        if any(text != content for text, (_, content, _) in zip(texts, found)):
            notes.append(hint)
        found = [_source(title, text, url) for text, (title, _, url) in zip(texts, found)]
        ctx.add_sources(found)
        return "\n\n".join(filter(None, [_as_text(found), *notes]))


class find_majors(Tool):
    """Lọc và so sánh điểm chuẩn từng ngành giữa các trường trên cả nước, xếp từ điểm cao xuống thấp.

    Dùng cho câu hỏi như "trường nào có ngành X", "26 điểm khối A00 học được ngành X ở đâu".
    """

    majors: list[str] = Field([], max_length=8, description=(
        "Các cụm từ có trong tên ngành, khớp một trong số đó là được. Nên kèm tên gọi khác, "
        "ví dụ ngành AI: ['trí tuệ nhân tạo', 'AI']; học bác sĩ: ['y khoa', 'y học cổ truyền', 'răng hàm mặt']. "
        "Người dùng không nêu ngành (hỏi ngành cao nhất, mọi ngành của trường...) thì bỏ trống, đừng tự chọn ngành"))
    subjects: str = Field("", description="Mã một tổ hợp môn, ví dụ A00")
    schools: list[str] = SCHOOLS
    provinces: list[str] = PROVINCES
    method: Literal["thpt", "hoc_ba", "hsa", "tsa", "vact", "spt", "vsat", "hsca", "qda", "ccqt", "ket_hop"] = Field("thpt", description=(
        "Phương thức xét tuyển: thpt (thang 30, một số ngành thang 40), hoc_ba, hsa (ĐGNL ĐHQGHN, thang 150), "
        "tsa (ĐGTD Bách khoa Hà Nội, thang 100), vact (ĐGNL ĐHQG TP.HCM, thang 1200), spt (ĐGNL Sư phạm Hà Nội), "
        "vsat (đánh giá đầu vào V-SAT), hsca (ĐGNL Sư phạm TP.HCM), qda (ĐGNL Bộ Quốc phòng), ccqt (SAT, ACT, IELTS...), ket_hop. "
        "Trước 2026 chỉ có thpt"))
    year: int | None = Field(None, ge=2020, le=LATEST_SCORE_YEAR, description="Bỏ trống để lấy năm mới nhất của từng trường")
    min_score: float | None = None
    max_score: float | None = Field(None, description="Điểm chuẩn cao nhất, ví dụ điểm thi của thí sinh")

    @property
    def label(self) -> str:
        parts = [f"Lọc điểm chuẩn {self.year or 'mới nhất'}"]
        if self.method != "thpt":
            parts.append(f"({METHODS[self.method].removeprefix('Điểm ')})")
        if self.majors:
            parts.append(f"ngành {', '.join(self.majors)}")
        if self.subjects:
            parts.append(f"tổ hợp {self.subjects}")
        if self.schools:
            parts.append(f"của {', '.join(self.schools)}")
        if self.provinces:
            parts.append(f"ở {', '.join(self.provinces)}")
        if self.min_score is not None:
            parts.append(f"từ {self.min_score:g}")
        if self.max_score is not None:
            parts.append(f"đến {self.max_score:g}")
        return " ".join(parts)

    async def run(self, ctx: RunContext) -> str:
        bounds = [b for b in (self.min_score, self.max_score) if b is not None]
        if not (self.majors or self.subjects or self.schools or bounds):
            raise ToolError("Cần ít nhất tên ngành, tổ hợp môn, tên trường hoặc khoảng điểm.")
        max_score = self.max_score
        if self.method == "thpt" and max_score is None and bounds and self.min_score <= MAX_30_SCALE:
            max_score = MAX_30_SCALE  # Trên 30 là ngành tính theo thang 40, không so sánh được
        schools, notes = await _resolve_all(self.schools)
        rows = await repo.find_scores(
            self.year, METHODS[self.method], self.majors, self.subjects, [*schools] or None, self.min_score, max_score,
            _provinces(self.provinces))
        # Agent hay tự lọc theo điểm của người dùng khi họ chỉ hỏi trường có ngành nào
        every = await repo.find_scores(
            self.year, METHODS[self.method], self.majors, self.subjects, [*schools],
            provinces=_provinces(self.provinces)) if schools and bounds else rows
        outside = self._outside(every, rows)
        if not rows and not outside:
            return (f"Không có ngành nào khớp trong điểm chuẩn {self.year or 'mới nhất'}. Có thể thử tên gọi khác, "
                    "phương thức khác, năm khác, hoặc search_universities với mục nganh_dao_tao.")
        compared = len(schools) > 1
        cells = [(school.name, school.acronym or "-", _place(school, r), r.major, r.subjects, str(r.year), f"{r.score:g}", r.note)
                 for school, r in rows]
        lines = _fit(cells, MAX_SCORE_ROWS, self._max_chars - TABLE_ROOM - len(outside), compared)
        table = _table(["Trường", "Viết tắt", "Tỉnh thành", "Ngành", "Tổ hợp môn", "Năm", "Điểm chuẩn", "Ghi chú"],
                       lines) if lines else "Không có ngành nào trong khoảng điểm này."
        table += outside
        has_latest = every[0][1].year == LATEST_SCORE_YEAR
        ctx.add_sources([_source(self.label, table + _hidden(rows, lines), SCORES_URL if has_latest else DATA_URL)])
        hint = "của các trường này, lọc theo majors hoặc xem từng trường" if compared else \
            "có điểm thấp hơn, đặt max_score hoặc lọc hẹp hơn"
        shown = set(map(id, lines))
        rest = _rest([f"{c[3][:80]} ({c[0] if c[1] == '-' else c[1]}) {c[6]} năm {c[5]}" for c in cells if id(c) not in shown], self._max_chars)
        more = f"\n\nCòn {len(rows) - len(lines)} dòng khác {hint} để xem tiếp.{rest}" if len(rows) > len(lines) else ""
        notes += _without_rows(schools, every)
        notes += _without_majors(schools, self.majors, [(school, r.major_key) for school, r in every])
        return "\n\n".join([f"{METHODS[self.method]}:", f"{table}{more}", *notes])

    def _outside(self, every: list, rows: list) -> str:
        """Các ngành khớp nhưng nằm ngoài khoảng điểm, gần khoảng đó nhất đứng trước."""
        shown = {r.id for _, r in rows}
        left = [(school, r) for school, r in every if r.id not in shown]
        if not left:
            return ""
        edges = [b for b in (self.min_score, self.max_score) if b is not None]
        left.sort(key=lambda row: min(abs(row[1].score - edge) for edge in edges))
        several = len({school.id for school, _ in every}) > 1
        names = [f"{r.major}{f' ({school.acronym or school.name})' if several else ''} {r.score:g}" for school, r in left[:MAX_OUTSIDE]]
        more = f"; và {len(left) - len(names)} ngành khác" if len(left) > len(names) else ""
        return (f"\n\nNgoài khoảng điểm đã lọc còn {len(left)} ngành khớp: {'; '.join(names)}{more}. "
                "Người dùng hỏi trường có ngành nào thì phải kể cả các ngành này.")


class find_tuition(Tool):
    """Lọc và so sánh học phí giữa các trường trên cả nước, xếp từ thấp đến cao.

    Dùng cho câu hỏi như "trường nào học phí dưới 20 triệu", "ngành X học ở đâu rẻ nhất", "trường nào miễn học phí".
    """

    majors: list[str] = Field([], max_length=8, description=(
        "Các cụm từ có trong tên ngành, khớp một trong số đó là được, nên kèm tên gọi khác. Bỏ trống để xét mọi ngành"))
    schools: list[str] = SCHOOLS
    provinces: list[str] = PROVINCES
    min_fee: float | None = Field(None, ge=0, le=1000, description="Triệu đồng mỗi NĂM; 5 triệu mỗi tháng là 50")
    max_fee: float | None = Field(None, ge=0, le=1000, description=(
        "Triệu đồng mỗi NĂM; 1 triệu mỗi tháng là 10. Đặt 0 để tìm nơi miễn học phí"))

    @property
    def label(self) -> str:
        parts = ["Lọc học phí"]
        if self.majors:
            parts.append(f"ngành {', '.join(self.majors)}")
        if self.schools:
            parts.append(f"của {', '.join(self.schools)}")
        if self.provinces:
            parts.append(f"ở {', '.join(self.provinces)}")
        if self.max_fee == 0:
            return " ".join([*parts, "được miễn"])
        if self.min_fee is not None:
            parts.append(f"từ {self.min_fee:g}")
        if self.max_fee is not None:
            parts.append(f"đến {self.max_fee:g}")
        if self.min_fee is not None or self.max_fee is not None:
            parts.append("triệu/năm")
        return " ".join(parts)

    async def run(self, ctx: RunContext) -> str:
        if not (self.majors or self.schools) and self.min_fee is None and self.max_fee is None:
            raise ToolError("Cần ít nhất tên ngành, tên trường hoặc khoảng học phí.")
        schools, notes = await _resolve_all(self.schools)
        today = date.today()
        rows = await repo.find_tuition(
            today.year if today.month >= 8 else today.year - 1, self.majors, [*schools] or None,
            *(None if fee is None else round(fee * MILLION) for fee in (self.min_fee, self.max_fee)),
            _provinces(self.provinces))
        if not rows:
            return ("Không có mức học phí nào khớp. Nhiều trường không ghi con số cụ thể: có thể xem mục hoc_phi "
                    "bằng lookup_universities hoặc tìm trên web.")
        # Các ngành cùng trường, cùng mức thu nằm chung một dòng
        groups: dict[tuple, list[str]] = {}
        for school, r in rows:
            year = f"{r.year}-{r.year + 1}" if r.year else "nguồn không ghi"
            key = (school.name, school.acronym or "-", _place(school, r), _fee(r), _fee_per_year(r), year, r.note)
            groups.setdefault(key, []).append(r.program)
        compared = len(schools) > 1
        room = self._max_chars - TABLE_ROOM
        for most in PROGRAMS_PER_ROW:
            cells = [(name, acronym, place, _programs(programs, most), *others)
                     for (name, acronym, place, *others), programs in groups.items()]
            lines = _fit(cells, MAX_TUITION_ROWS, room, compared)
            # Bớt tên ngành trước khi phải bỏ cả dòng
            if len(lines) == min(len(cells), MAX_TUITION_ROWS) and sum(len(_row(line)) for line in lines) <= PROGRAMS_ROOM:
                break
        table = _table(["Trường", "Viết tắt", "Tỉnh thành", "Ngành, chương trình", "Mức thu", "Quy ra mỗi năm",
                        "Năm học", "Ghi chú"], lines)
        latest = any(r.year and r.year > DATA_DATE.year for _, r in rows)
        ctx.add_sources([_source(self.label, table + _hidden(groups, lines), TUITION_URL if latest else DATA_URL)])
        hint = "của các trường này, lọc theo majors hoặc xem từng trường" if compared else "có mức cao hơn, đặt min_fee"
        shown = set(map(id, lines))
        rest = _rest([f"{c[3][:80]} ({c[0] if c[1] == '-' else c[1]}) {c[5]} năm học {c[6]}" for c in cells if id(c) not in shown], self._max_chars)
        more = f"\n\nCòn {len(groups) - len(lines)} dòng khác {hint} để xem tiếp.{rest}" if len(groups) > len(lines) else ""
        if any(MORE_PROGRAMS in line[3] for line in lines):
            notes.append(f"Dòng có '{MORE_PROGRAMS}' chưa kể hết ngành: ngành không thấy tên thì gọi lại với đúng tên ngành đó, đừng đoán nó ở dòng nào.")
        notes += _without_rows(schools, rows)
        # Mức chung áp dụng cho cả ngành không được nêu tên; có lọc theo tiền thì thiếu dòng không có nghĩa là không có ngành
        named = {i: s for i, s in schools.items() if not any(r.broad and school.id == i for school, r in rows)}
        if self.min_fee is None and self.max_fee is None:
            notes += _without_majors(named, self.majors, [(school, r.program_key) for school, r in rows])
        return ("Dấu ≈ là ước tính theo 10 tháng, 2 học kỳ hoặc 34 tín chỉ mỗi năm, khoá 4 năm. "
                f"Dòng ghi năm học trước {LATEST_SCORE_YEAR}-{LATEST_SCORE_YEAR + 1} là mức cũ, trường có thể đã tăng; "
                "mức mới do trang tổng hợp quy ra mỗi năm, có trường chỉ là mức trung bình, nên khuyên người dùng xem lại ở trang của trường. "
                "Dòng ghi theo khối, hệ hoặc 'Mọi ngành' là mức chung, phải xem có đúng với ngành đang hỏi không. "
                f"Bảng chưa có các trường không công bố con số.\n\n" + "\n\n".join([f"{table}{more}", *notes]))


def _range(low: float, high: float, form: str) -> str:
    return " - ".join(dict.fromkeys(format(value, form) for value in (low, high)))


def _programs(names: list[str], most: int) -> str:
    names = list(dict.fromkeys(names))
    more = len(names) - most
    return "; ".join(names[:most]) + (f" và {more} {MORE_PROGRAMS}" if more > 0 else "")


def _fee(row: TuitionFee) -> str:
    if row.max_fee == 0:
        return "Miễn học phí"
    return f"{_range(row.min_fee, row.max_fee, ',').replace(',', '.')} đ/{row.unit}"


def _fee_per_year(row: TuitionFee) -> str:
    amount = _range(round(row.min_per_year / MILLION, 1), round(row.max_per_year / MILLION, 1), "g").replace(".", ",")
    return f"{'≈ ' if row.estimated else ''}{amount} triệu"


class search_universities(Tool):
    """Tìm các trường trên cả nước có thông tin khớp với một ý, khi chưa biết trường nào.

    Trả về mỗi trường một đoạn khớp nhất, xếp theo độ liên quan. Phải đọc từng đoạn để loại trường không đúng ý.
    """

    queries: list[str] = Field(min_length=1, max_length=5, description=(
        "2-5 cách diễn đạt khác nhau của cùng một ý, đúng từ ngữ trang tuyển sinh hay dùng, mỗi cách 1-6 từ, "
        "kèm từ đồng nghĩa, tên đầy đủ và viết tắt. Bỏ các từ chung như 'trường'. "
        "Ví dụ 'học hết cấp 2' → ['tốt nghiệp THCS', 'trung học cơ sở', 'hệ trung cấp']"))
    section: Literal["thong_tin_chung", "hoc_phi", "tuyen_sinh", "nganh_dao_tao"] = Field(description=(
        "thong_tin_chung: địa chỉ, loại hình (Công lập, Dân lập, Tư thục); hoc_phi: chính sách học phí, lộ trình tăng, miễn giảm, "
        "hỗ trợ (so số tiền thì dùng find_tuition); tuyen_sinh: phương thức, hồ sơ, "
        "đối tượng, phạm vi; nganh_dao_tao: tên các ngành"))
    provinces: list[str] = PROVINCES

    @property
    def label(self) -> str:
        place = f" ở {', '.join(self.provinces)}" if self.provinces else ""
        return f"Tìm “{self.queries[0]}” trong {TOPICS[self.section]} của các trường{place}"

    async def run(self, ctx: RunContext) -> str:
        rows = await search(self.queries, self.section, MAX_RESULTS, _provinces(self.provinces))
        if not rows:
            return "Kho dữ liệu không có thông tin này."
        items = rows_that_fit([
            f"### {row.name} - {', '.join(row.provinces) or 'không rõ tỉnh'} ({_age(row.year, row.collected)})\n{row.label}: {row.content}"
            for row in rows], self._max_chars - 100, "\n\n")
        found = "\n\n".join(items)
        ctx.add_sources([_source(self.label, found, DATA_URL)])
        return f"{len(items)} trường khớp nhất, có thể còn trường khác:\n\n{found}"


UNIVERSITY_TOOLS: tuple[type[Tool], ...] = (lookup_universities, find_majors, find_tuition, search_universities)
