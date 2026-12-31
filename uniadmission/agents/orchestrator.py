"""Agent điều phối: nói chuyện với người dùng, tự gọi tool và giao việc cho agent tìm web."""

import asyncio
import logging
import re
import time
from typing import Callable, Sequence

from langchain_core.messages import HumanMessage, SystemMessage

from uniadmission.agents import prompts
from uniadmission.agents.base import Agent, ask_once
from uniadmission.agents.history import Message, cut, recent, with_known_data
from uniadmission.agents.web_researcher import research_web
from uniadmission.core.config import settings
from uniadmission.core.types import GenerationParams, Source
from uniadmission.database.models import University
from uniadmission.database.repositories import universities
from uniadmission.llm.providers import ServerProvider
from uniadmission.rag.text import search_key
from uniadmission.tools.base import RunContext
from uniadmission.tools.schools import find_schools
from uniadmission.tools.universities import UNIVERSITY_TOOLS

logger = logging.getLogger(__name__)

NAME = "Điều phối"
MAX_STEPS = 6
MAX_SECONDS = 40
MAX_WEB_TASKS = 3
SERVER_WEB_TASKS = 1  # Các agent tìm web dùng chung một GPU chậm với agent điều phối
API_ROOM = 96_000  # Ký tự cho hội thoại với model có context rất lớn
MAX_KNOWN_CHARS = 8_000
MAX_HINTS = 4
PARAMS = GenerationParams(temperature=0.5, max_tokens=4096)
FOLLOW_UP_PARAMS = GenerationParams(temperature=0, max_tokens=300)
FOLLOW_UP_SECONDS = 6  # Lâu hơn thì bỏ qua bước này
FOLLOW_UP_MESSAGES, FOLLOW_UP_CHARS = 6, 1_500  # Số tin nhắn trước đó được xem, và độ dài mỗi tin
MAX_FOLLOW_UP = 500  # Tin nhắn dài hơn thì tự nó đã đủ ý
MIN_FOLLOW_UP_CONTEXT = 12_000  # Context nhỏ hơn thì phần thêm vào câu hỏi lấy mất chỗ của kết quả tra cứu
_MEANING = re.compile(r"^\W*CÂU\W*:[\s*]*(.+)$", re.M)
_LOOK_UP = re.compile(r"^\W*TRA\W*:\W*(CÓ|KHÔNG)\b", re.M)


async def run_orchestrator(
    question: str, history: Sequence[Message], ctx: RunContext,
    on_text: Callable[[str], None] | None = None, known: Sequence[Source] = (),
) -> str:
    """`known`: dữ liệu đã tra ở những câu trước, cũ trước mới sau."""
    web = bool(settings.brave_api_key)
    on_server = isinstance(ctx.provider, ServerProvider)
    ctx.deadline = time.monotonic() + MAX_SECONDS * (ctx.provider.patience if ctx.provider else 1)
    ctx.web_tasks_left = SERVER_WEB_TASKS if on_server else MAX_WEB_TASKS
    meaning, look_up = await _follow_up(question, history, known, ctx) if history else ("", False)
    # Câu hỏi nối tiếp ("còn học phí thì sao?") chỉ rõ nghĩa khi đi cùng câu trước
    ctx.question = meaning or "\n".join([*(m.text for m in history if m.role == "user"), question][-2:])
    agent = Agent(
        name=NAME, prompt=prompts.orchestrator(web, ctx.web_tasks_left),
        tools=(*UNIVERSITY_TOOLS, research_web) if web else UNIVERSITY_TOOLS,
        max_steps=MAX_STEPS, params=PARAMS)
    context = ctx.provider.context if ctx.provider else None
    room = agent.room(context) if context else API_ROOM
    question = cut(question, room // 2)
    explained = "\n\n" + prompts.MEANING.format(meaning=meaning) if meaning and meaning != question else ""
    schools = await universities.list_universities()
    hint = explained + _school_hint(question + explained, schools)
    if look_up:
        # Không kèm dữ liệu cũ: thấy nó, LLM hay coi như đã tra xong rồi trả lời luôn
        hint += "\n\n" + prompts.LOOK_UP
    elif known:
        question = with_known_data(question, ctx.question, known, schools, min(MAX_KNOWN_CHARS, room // 5))
    question += hint
    return await agent.run([*recent(history, room // 4), HumanMessage(question)], ctx, on_text)


async def _follow_up(question: str, history: Sequence[Message], known: Sequence[Source], ctx: RunContext) -> tuple[str, bool]:
    """Tin nhắn viết lại cho đủ ý, và có phải tra cứu mới không. Không làm được thì trả về ("", False)."""
    context = ctx.provider.context if ctx.provider else None
    if len(question) > MAX_FOLLOW_UP or (context and context < MIN_FOLLOW_UP_CONTEXT):
        return "", False
    lines = [f"{'Người dùng' if m.role == 'user' else 'Trợ lý'}: {cut(m.text, FOLLOW_UP_CHARS)}" for m in history[-FOLLOW_UP_MESSAGES:]]
    titles = "; ".join(dict.fromkeys(s["title"] for s in known))
    request = prompts.FOLLOW_UP_ASK.format(
        history="\n\n".join(lines), known=cut(titles, FOLLOW_UP_CHARS) or "không có", question=question)
    try:
        async with asyncio.timeout(FOLLOW_UP_SECONDS * (ctx.provider.patience if ctx.provider else 1)):
            text, _ = await ask_once(
                f"{NAME}: hiểu câu hỏi", [SystemMessage(prompts.FOLLOW_UP), HumanMessage(request)], FOLLOW_UP_PARAMS, ctx)
    except Exception as exc:  # Bước phụ: hỏng thì vẫn trả lời như bình thường
        logger.warning("Không làm rõ được câu hỏi nối tiếp: %r", exc)
        return "", False
    meaning, look_up = _MEANING.search(text), _LOOK_UP.search(text)
    if not meaning or not look_up:
        logger.info("Kết quả làm rõ câu hỏi không dùng được: %s", text[:300])
        return "", False
    return meaning[1].strip()[:2 * MAX_FOLLOW_UP], look_up[1] == "CÓ"


def _school_hint(question: str, schools: Sequence[University]) -> str:
    """Giải nghĩa tên trường viết tắt: model hay bỏ sót khi người dùng gõ thường, không dấu ("neu marketing")."""
    text = search_key(question)
    names = [s.name for s in find_schools(question, schools) if search_key(s.name) not in text]
    if not names or len(names) > MAX_HINTS:
        return ""
    # Chỉ là gợi ý: "neu em được 25 điểm" cũng khớp với NEU
    return f"\n\n(Tên trường có thể được nhắc tới: {'; '.join(names)}. Không hợp với câu hỏi thì bỏ qua.)"
