"""Agent điều phối: nói chuyện với người dùng, tự gọi tool và giao việc cho agent tìm web."""

import time
from typing import Callable, Sequence

from langchain_core.messages import HumanMessage

from uniadmission.agents import prompts
from uniadmission.agents.base import Agent
from uniadmission.agents.history import Message, cut, recent, with_known_data
from uniadmission.agents.web_researcher import research_web
from uniadmission.core.config import settings
from uniadmission.core.types import GenerationParams, Source
from uniadmission.database.repositories import universities
from uniadmission.llm.providers import ServerProvider
from uniadmission.tools.base import RunContext
from uniadmission.tools.universities import UNIVERSITY_TOOLS

MAX_STEPS = 6
MAX_SECONDS = 40
MAX_WEB_TASKS = 3
SERVER_WEB_TASKS = 1  # Các agent tìm web dùng chung một GPU chậm với agent điều phối
API_ROOM = 96_000  # Ký tự cho hội thoại với model có context rất lớn
MAX_KNOWN_CHARS = 8_000
PARAMS = GenerationParams(temperature=0.5, max_tokens=4096)


async def run_orchestrator(
    question: str, history: Sequence[Message], ctx: RunContext,
    on_text: Callable[[str], None] | None = None, known: Sequence[Source] = (),
) -> str:
    """`known`: dữ liệu đã tra ở những câu trước, cũ trước mới sau."""
    web = bool(settings.brave_api_key)
    on_server = isinstance(ctx.provider, ServerProvider)
    ctx.deadline = time.monotonic() + MAX_SECONDS * (ctx.provider.patience if ctx.provider else 1)
    ctx.web_tasks_left = SERVER_WEB_TASKS if on_server else MAX_WEB_TASKS
    # Câu hỏi nối tiếp ("còn học phí thì sao?") chỉ rõ nghĩa khi đi cùng câu trước
    ctx.question = "\n".join([*(m.text for m in history if m.role == "user"), question][-2:])
    agent = Agent(
        name="Điều phối", prompt=prompts.orchestrator(web, ctx.web_tasks_left),
        tools=(*UNIVERSITY_TOOLS, research_web) if web else UNIVERSITY_TOOLS,
        max_steps=MAX_STEPS, params=PARAMS)
    context = ctx.provider.context if ctx.provider else None
    room = agent.room(context) if context else API_ROOM
    question = cut(question, room // 2)
    if known:
        question = with_known_data(
            question, ctx.question, known, await universities.list_universities(), min(MAX_KNOWN_CHARS, room // 5))
    return await agent.run([*recent(history, room // 4), HumanMessage(question)], ctx, on_text)
