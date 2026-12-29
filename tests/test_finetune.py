import json
from collections import Counter

from finetune import checks
from finetune.evaluate import NAMES, QUESTIONS, grade
from finetune.runner import Turn
from uniadmission.agents.history import LOST
from uniadmission.database.models import University

SCHOOLS = [University(id=1, code="BKA", acronym="HUST", name="Đại học Bách khoa Hà Nội", aliases=[], provinces=["Hà Nội"]),
           University(id=2, code="DDK", acronym="DUT", name="Đại học Bách Khoa Đà Nẵng", aliases=[], provinces=["Đà Nẵng"])]


def turn(answer, calls=(), result="", question="hỏi"):
    calls = [{"type": "function", "function": {"name": n, "arguments": a}} for n, a in calls]
    messages = [{"role": "system", "content": ""}, {"role": "user", "content": question}]
    if calls:
        messages += [{"role": "assistant", "content": "", "tool_calls": calls}, {"role": "tool", "content": result}]
    return Turn(question, answer, messages=[*messages, {"role": "assistant", "content": answer}], calls=[c["function"] for c in calls])


def test_numbers_are_traced_to_the_source():
    source = "| 25 | 28.84 | 30642500 | 1600 |"
    assert checks.ungrounded("UET 25, NEU 28,84, chênh 3,84; 30,6 triệu; 1.600 chỉ tiêu; 3 phương thức", source) == []
    assert checks.ungrounded("lấy 27,31 điểm, 450 chỉ tiêu", source) == ["27,31", "450"]
    assert checks.has_number("25.400.000 đồng", 25.4) and not checks.has_number("125,4", 25.4)
    assert checks.has_number("36.666.667 đồng", 36.7) and not checks.has_number("28,5", 29) and not checks.has_number("23,5", 23.48)


def test_invented_arguments_are_found():
    wrong = turn("27", [("find_majors", {"schools": ["DUT", "HUST"], "provinces": ["Đà Nẵng"]})], "27", "điểm DUT")
    assert checks.problems(wrong, "điểm DUT", SCHOOLS) == ["tự thêm tỉnh Đà Nẵng", "tự thêm trường HUST"]
    right = turn("27", [("find_majors", {"schools": ["DUT"]})], "27", "điểm bách khoa đà nẵng")
    assert checks.problems(right, "điểm bách khoa đà nẵng", SCHOOLS) == []


def test_grading():
    assert grade({"numbers": [25], "text": ["UET"]}, turn("UET lấy 25,0 điểm")) == []
    assert grade({"numbers": [25]}, turn("UET lấy 26 điểm")) == ["thiếu số 25"]
    assert grade({"ask": True}, turn("Bạn hỏi trường nào?")) == [] and grade({"ask": True}, turn("UET 25 điểm"))
    assert grade({"tools": []}, turn("Chào bạn", [("find_majors", {})])) == ["gọi tool thừa: find_majors"]


def test_question_set():
    cases = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    assert [c["id"] for c in cases] == list(range(1, 51)) and set(Counter(c["kind"] for c in cases)) == set(NAMES)


def test_scales_and_short_school_names_are_accepted():
    assert checks.ungrounded("HSA 94 điểm (thang 150), thang điểm 30", "94") == []
    typed = turn("27", [("find_majors", {"schools": ["HUST"], "provinces": ["Hà Nội"]})], "27", "diem bach khoa ha noi")
    assert checks.problems(typed, "diem bach khoa ha noi", SCHOOLS) == []


def test_wrong_subject_blocks_are_found():
    answer = "**A00** (Toán – Lý – Hóa), D09 (Toán – Văn – Anh), X01 (Toán, Văn, GDKT&PL), D14 (Văn, Sử, Anh)"
    assert checks.wrong_blocks(answer, "") == ["D09", "X01"]
    assert checks.wrong_blocks(answer, "X01 (Toán, Văn, GDKT&PL)") == ["D09"]


def test_foreign_language_blocks_personas_and_lost_tables():
    assert checks.wrong_blocks("D02 (Toán – Ngữ văn – Tiếng Nga), Q00 (Ngữ văn – Toán – Tiếng Nga)", "") == ["Q00"]
    assert checks.problems(turn("Em cần thêm gì thì cho chị biết nhé"), "hỏi", SCHOOLS) == ["tự xưng anh, chị"]
    assert checks.problems(turn("Anh/chị cho biết thêm nhé"), "hỏi", SCHOOLS) == []
    assert checks.problems(turn("Bạn được bao nhiêu điểm (ví dụ 24 điểm khối A00)?"), "hỏi", SCHOOLS) == []
    question = LOST.format(titles="Tuyển sinh PXU: 16 điểm") + "\n\ncó xét học bạ không"
    assert checks.problems(turn("Có, từ 16 điểm", question=question), "hỏi", SCHOOLS) == ["không tra lại bảng đã mất"]
    again = turn("Có, từ 16 điểm", [("lookup_universities", {"sections": ["tuyen_sinh"]})], "16", question)
    assert checks.problems(again, "hỏi", SCHOOLS) == []
