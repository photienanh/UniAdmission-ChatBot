"""Agent điều phối: nói chuyện với người dùng, tự gọi tool và giao việc cho agent tìm web."""

import time
from typing import Callable

from langchain_core.messages import AIMessage, HumanMessage

from uniadmission.agents import prompts
from uniadmission.agents.base import Agent
from uniadmission.agents.web_researcher import research_web
from uniadmission.core.config import settings
from uniadmission.core.types import GenerationParams
from uniadmission.database.models import ChatMessage
from uniadmission.tools.base import RunContext
from uniadmission.tools.universities import UNIVERSITY_TOOLS

MAX_STEPS = 6
MAX_SECONDS = 40
MAX_WEB_TASKS = 3
PARAMS = GenerationParams(temperature=0.5, max_tokens=4096)


async def run_orchestrator(
    question: str, history: list[ChatMessage], ctx: RunContext,
    on_text: Callable[[str], None] | None = None,
) -> str:
    web = bool(settings.brave_api_key)
    ctx.deadline = time.monotonic() + MAX_SECONDS * (ctx.provider.patience if ctx.provider else 1)
    ctx.web_tasks_left = MAX_WEB_TASKS
    agent = Agent(
        name="Điều phối", prompt=prompts.orchestrator(web, MAX_WEB_TASKS),
        tools=(*UNIVERSITY_TOOLS, research_web) if web else UNIVERSITY_TOOLS,
        max_steps=MAX_STEPS, params=PARAMS)
    past = [AIMessage(m.text) if m.role == "bot" else HumanMessage(m.text) for m in history]
    return await agent.run([*past, HumanMessage(question)], ctx, on_text)
