"""Chọn phần của hội thoại trước đó để gửi lại cho LLM."""

from typing import Protocol, Sequence

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from uniadmission.core.types import Source
from uniadmission.database.models import University
from uniadmission.tools.excerpt import SHORTENED, excerpts
from uniadmission.tools.schools import find_schools

MAX_MESSAGES = 16
MAX_OLD_QUESTION = 200
NO_ANSWER = "(Chưa trả lời)"
CUT = "\n[Đã cắt bớt vì quá dài]"
MIN_KNOWN = 500  # Mỗi nguồn cũ cần ít nhất chừng này ký tự mới có ích
KNOWN_TAG = "du_lieu_da_tra"
LOST = "(Bảng đã tra ở câu trước quá dài nên không gửi lại: {titles}. Câu hỏi cần số liệu trong đó thì phải tra lại, đừng suy ra từ câu trả lời trước.)"
MAX_LOST = 400


class Message(Protocol):
    role: str
    text: str


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:max(0, limit - len(CUT))] + CUT


def recent(history: Sequence[Message], limit: int) -> list[BaseMessage]:
    """Các tin nhắn gần nhất, tổng cộng khoảng `limit` ký tự.

    Khi quá dài thì bỏ hẳn một nửa thay vì mỗi câu bỏ một ít: nhờ vậy phần đầu giữ nguyên qua nhiều câu hỏi và máy
    chủ dùng lại được bộ nhớ đệm. Lần bỏ nào xảy ra ở đâu chỉ phụ thuộc vào các tin nhắn, nên tính lại vẫn ra như cũ.
    Điều người dùng từng nói ở phần bị bỏ (điểm, tổ hợp, sở thích...) được giữ lại ngắn gọn.
    """
    texts = [cut(m.text or NO_ANSWER, limit // 2) for m in history]
    start = size = 0
    for end, message in enumerate(history, 1):
        size += len(texts[end - 1])
        if message.role == "user" or (size <= limit and end - start <= MAX_MESSAGES):
            continue
        # Luôn giữ câu hỏi và câu trả lời cuối
        while start < end - 2 and (
                size > limit // 2 or end - start > MAX_MESSAGES // 2 or history[start].role != "user"):
            size -= len(texts[start])
            start += 1

    kept = [HumanMessage(t) if m.role == "user" else AIMessage(t) for m, t in zip(history[start:], texts[start:])]
    if kept and (dropped := _old_questions(history[:start], limit // 4)):
        note = f"(Trước đó người dùng đã nói: {dropped})"
        if kept[0].type == "human":
            kept[0] = HumanMessage(f"{note}\n\n{kept[0].text}")
        else:
            kept.insert(0, HumanMessage(note))
    return kept


def _old_questions(history: Sequence[Message], limit: int) -> str:
    kept: list[str] = []
    for message in reversed(history):
        if message.role != "user":
            continue
        text = " ".join(message.text.split())
        text = f"“{text if len(text) <= MAX_OLD_QUESTION else text[:MAX_OLD_QUESTION] + '...'}”"
        limit -= len(text) + 2
        if limit < 0:
            break
        kept.append(text)
    return "; ".join(reversed(kept))


def with_known_data(
    question: str, about: str, known: Sequence[Source], schools: Sequence[University], limit: int,
) -> str:
    """Câu hỏi kèm dữ liệu đã tra ở các câu trước, rút gọn theo `about`, để câu hỏi nối tiếp không phải tra lại.

    Đặt ở tin nhắn cuối chứ không chen vào lịch sử, để phần lịch sử không đổi giữa các câu hỏi.
    """
    known = list({s["title"]: s for s in known}.values())
    if asked := find_schools(question, schools):
        # Chuyển sang trường khác thì dữ liệu cũ chỉ tốn chỗ
        names = [s.name for s in asked]
        known = [s for s in known if any(name in s["title"] or name in s["text"] for name in names)]
    # Thiếu dòng hay thiếu bảng của một trường đều khiến LLM kết luận sai cao nhất, thấp nhất, nên các bảng phải đủ cả;
    # không đủ chỗ thì để nó tra lại
    tables, prose = [s for s in known if _has_table(s)], [s for s in known if not _has_table(s)]
    size = sum(len(s["title"]) + len(s["text"]) + 5 for s in tables)
    lost = ""
    if size > limit or any(SHORTENED in s["text"] for s in tables):
        lost = LOST.format(titles=cut("; ".join(s["title"] for s in tables), MAX_LOST))
        tables, size = [], len(lost)
    limit -= size
    prose = prose[-(limit // MIN_KNOWN):] if limit >= MIN_KNOWN else []
    room = limit - sum(len(s["title"]) + 5 for s in prose)
    texts = [*(s["text"] for s in tables), *excerpts([(s["text"], "") for s in prose], room, about)]
    data = "\n\n".join(f"## {s['title']}\n{text}" for s, text in zip([*tables, *prose], texts)).replace(KNOWN_TAG, "")
    return "\n\n".join(filter(None, [data and f"<{KNOWN_TAG}>\n{data}\n</{KNOWN_TAG}>", lost, question]))


def _has_table(source: Source) -> bool:
    return "\n|" in source["text"] or source["text"].startswith("|")
