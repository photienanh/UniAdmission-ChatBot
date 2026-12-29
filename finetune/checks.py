"""Các phép kiểm tra tự động trên câu trả lời: số liệu có nguồn không, tham số tool có tự thêm không."""

import re
from functools import lru_cache

from finetune.runner import Turn
from uniadmission.agents.history import LOST
from uniadmission.database.models import University
from uniadmission.rag.text import strip_accents
from uniadmission.tools.provinces import current_province
from uniadmission.tools.schools import find_schools, normalize, resolve_school, school_names

_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?![\w])")
_GROUPED = re.compile(r"\d{1,3}(?:[.,]\d{3})+")
_LEAK = re.compile(r"lookup_universities|find_majors|find_tuition|search_universities|research_web|du_lieu_da_tra|kho dữ liệu", re.I)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_REGION = re.compile(r"miền|vùng|khu vực|tây nguyên|tây bắc|đông bắc|đồng bằng|duyên hải|trung bộ|nam bộ|bắc bộ|gần")
_SUBJECTS = re.compile(r"\b[a-dhkmnqrstvx]\d\d\b|khối|tổ hợp|toán|văn|anh|lý|hoá|hóa|sinh|sử|địa|to hop|khoi|toan")
_NOT_FOUND = re.compile(r"không (?:tìm )?thấy|chưa (?:tìm )?thấy|không có|chưa có|không tồn tại|không đào tạo|chưa đào tạo|không tuyển|chưa công bố", re.I)
_SCALE = re.compile(r"thang(?: điểm)?(?: là)? \d+(?:[.,]\d+)?", re.I)  # "thang 150": có trong mô tả tool chứ không ở kết quả
_KIND = re.compile(r"^(?:đại học|học viện|cao đẳng) ")
_BLOCK = re.compile(r"\b([A-Z]\d\d)\b\**\s*[(:]\s*([^()|;\n]{8,60})")
_SUBJECT_WORDS = {"toán": "T", "văn": "V", "lý": "L", "lí": "L", "vật": "L", "hóa": "H", "hoá": "H", "sinh": "S", "sử": "U", "địa": "D",
                  "anh": "A", "tin": "I", "gdcd": "G", "gdkt": "G", "pháp luật": "G", "công nghệ": "C",
                  "tiếng nga": "R", "tiếng pháp": "P", "tiếng trung": "Z", "tiếng đức": "Đ", "tiếng nhật": "J", "tiếng hàn": "K"}
# Các tổ hợp hay gặp; tổ hợp khác thì phải thấy đúng cách ghi đó trong kết quả tra cứu
BLOCKS = {"A00": "TLH", "A01": "TLA", "A02": "TLS", "A07": "TUD", "B00": "THS", "B03": "TSV", "B08": "TSA", "C00": "VUD", "C01": "VTL",
          "C02": "VTH", "C03": "VTU", "C04": "VTD", "D01": "VTA", "D02": "VTR", "D03": "VTP", "D04": "VTZ", "D05": "VTĐ", "D06": "VTJ",
          "D07": "THA", "D08": "TSA", "D09": "TUA", "D10": "TDA", "D14": "VUA",
          "D15": "VDA", "X06": "TLI", "X26": "TIA"}
_EXAMPLE = re.compile(r"(?:ví dụ|vd|chẳng hạn)[^)?\n]*", re.I)
_ELDER = re.compile(r"\bcho (?:anh|chị|cô|thầy) biết\b|\bem cho anh chị biết\b|\bđể (?:anh|chị|anh chị) (?:tư vấn|tra|kiểm tra)\b|\banh chị sẽ tư vấn\b", re.I)  # Tự xưng là anh, chị của người hỏi
_LOST = LOST.split("{")[0]
MAX_COUNT = 12  # Số đếm nhỏ trong câu văn ("3 phương thức") không cần nguồn


def readings(token: str) -> set[float]:
    """Các cách hiểu một con số: "1.600" là 1600 hoặc 1,6; "25.400.000" còn là 25,4 (triệu)."""
    values = set()
    if _GROUPED.fullmatch(token):
        values.add(float(re.sub(r"[.,]", "", token)))
    if len(re.findall(r"[.,]", token)) <= 1:
        values.add(float(token.replace(",", ".")))
    return values | {v / 1e6 for v in values if v >= 1e5}


@lru_cache(maxsize=256)
def numbers(text: str) -> frozenset[float]:
    return frozenset(value for token in _NUMBER.findall(text) for value in readings(token))


def has_number(text: str, expected: float) -> bool:
    """Đáp án ghi 36.7 thì 36.666.667 đồng cũng đúng; đáp án là số nguyên thì phải khớp hẳn."""
    decimals = len(str(expected).partition(".")[2]) if expected != int(expected) else 2
    return any(abs(value - expected) <= 0.5 * 10 ** -decimals + 1e-9 for value in numbers(text))


def ungrounded(answer: str, sources: str) -> list[str]:
    """Các con số trong câu trả lời không có trong nguồn, cũng không phải làm tròn hay hiệu, tổng của hai số có nguồn."""
    known = numbers(sources)
    answer = _SCALE.sub("", answer)
    tokens = list(dict.fromkeys(_NUMBER.findall(answer)))

    def is_known(token: str) -> bool:
        decimals = len(re.split(r"[.,]", token)[-1]) if re.search(r"[.,]", token) else 0
        return any(value in known or any(abs(k - value) <= 0.5 * 10 ** -decimals + 1e-9 for k in known if k > MAX_COUNT)
                   if decimals else value in known or value <= MAX_COUNT for value in readings(token))

    good = [t for t in tokens if is_known(t)]
    base = {v for t in good for v in readings(t)}
    derived = {round(abs(a - b), 2) for a in base for b in base} | {round(a + b, 2) for a in base for b in base}
    return [t for t in tokens if t not in good and not any(round(v, 2) in derived for v in readings(t))]


def _blocks(text: str) -> list[tuple[str, str]]:
    """Các tổ hợp được giải nghĩa trong văn bản: "D09 (Toán, Sử, Anh)" thành ("D09", "ATU")."""
    found = []
    for code, words in _BLOCK.findall(text):
        subjects = {letter for word, letter in _SUBJECT_WORDS.items() if re.search(rf"\b{word}\b", words.lower())}
        if len(subjects) >= 3:
            found.append((code, "".join(sorted(subjects))))
    return found


def wrong_blocks(answer: str, sources: str) -> list[str]:
    """Tổ hợp môn bị ghi sai môn."""
    known = {(code, "".join(sorted(subjects))) for code, subjects in BLOCKS.items()} | set(_blocks(sources))
    return [code for code, subjects in _blocks(answer) if (code, subjects) not in known]


def asks_back(turn: Turn) -> bool:
    return "?" in turn.answer and not turn.calls and len(turn.answer) < 900


def says_not_found(answer: str) -> bool:
    return bool(_NOT_FOUND.search(answer))


def invented_filters(turn: Turn, said: str) -> list[str]:
    """Bộ lọc mà model tự thêm dù người dùng (`said`: mọi điều họ đã nói) không nêu."""
    said_low, problems = said.lower(), []
    plain = strip_accents(normalize(said))
    for call in turn.calls:
        args = call["arguments"]
        for name in args.get("provinces") or []:
            places = {strip_accents(normalize(n)) for n in (name, current_province(name) or name)}
            if not any(place in plain for place in places) and not _REGION.search(said_low):
                problems.append(f"tự thêm tỉnh {name}")
        if args.get("subjects") and not _SUBJECTS.search(said_low):
            problems.append(f"tự thêm tổ hợp {args['subjects']}")
        if any(args.get(k) is not None for k in ("min_score", "max_score", "min_fee", "max_fee")) and not re.search(r"\d|miễn|mien|rẻ|re |thấp|thap|cao", said_low):
            problems.append("tự thêm khoảng điểm, học phí")
    return problems


def _mentioned(text: str, school: University) -> bool:
    if find_schools(text, [school]):
        return True
    # Người ta hay bỏ "Đại học": "bách khoa đà nẵng", "kinh tế quốc dân"
    plain = f" {strip_accents(normalize(text))} "
    names = (_KIND.sub("", name) for name in school_names(school))
    return any(f" {strip_accents(name)} " in plain for name in names if " " in name)


def invented_schools(turn: Turn, schools: list[University]) -> list[str]:
    """Trường mà model đem đi tra dù chưa ai nhắc tới: người dùng, các câu trả lời trước, hay kết quả tra cứu trước đó."""
    messages, found = turn.messages, []
    last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
    for i, message in enumerate(messages[last_user:], last_user):
        for call in message.get("tool_calls", []):
            seen = "\n".join(m["content"] for m in messages[1:i])
            for name in call["function"]["arguments"].get("schools") or []:
                matches = resolve_school(name, schools)
                if matches and not any(_mentioned(seen, school) for school in matches):
                    found.append(f"tự thêm trường {name}")
    return found


def problems(turn: Turn, said: str, schools: list[University]) -> list[str]:
    """Lý do không nên dùng câu trả lời này làm mẫu; rỗng là dùng được."""
    if turn.error or not turn.answer.strip():
        return [turn.error or "trả lời rỗng"]
    sources = "\n".join(m["content"] for m in turn.messages[:-1])
    found = invented_filters(turn, said) + invented_schools(turn, schools)
    if turn.truncated:
        found.append("bị cụt")
    if turn.out_of_steps:
        found.append("hết lượt tra cứu")
    if "Công cụ gặp lỗi" in sources or "Tham số không hợp lệ" in sources:
        found.append("tool lỗi")
    if match := _LEAK.search(turn.answer):
        found.append(f"nhắc tới {match[0]}")
    if _CJK.search(turn.answer):
        found.append("lẫn chữ Trung, Nhật, Hàn")
    if _ELDER.search(turn.answer):
        found.append("tự xưng anh, chị")
    question = next(m["content"] for m in reversed(turn.messages) if m["role"] == "user")
    if _LOST in question and not turn.calls and any(v > MAX_COUNT for v in numbers(turn.answer)):
        found.append("không tra lại bảng đã mất")
    # Hỏi lại thì được nêu số làm ví dụ: "ví dụ 24 điểm khối A00"
    if missing := ungrounded(_EXAMPLE.sub("", turn.answer) if asks_back(turn) else turn.answer, sources):
        found.append(f"số không có nguồn: {', '.join(missing[:5])}")
    if wrong := wrong_blocks(turn.answer, sources):
        found.append(f"ghi sai môn của tổ hợp: {', '.join(wrong)}")
    return found
