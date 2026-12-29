"""Agent tìm web: tự tìm, chọn trang để đọc, đổi từ khoá khi cần, rồi báo cáo cho agent điều phối.

Tách thành agent riêng để nội dung dài của các trang web không lẫn vào hội thoại với người dùng.
"""

import time
from dataclasses import replace

from langchain_core.messages import HumanMessage
from pydantic import Field

from uniadmission.agents import prompts
from uniadmission.agents.base import Agent
from uniadmission.core.types import GenerationParams
from uniadmission.llm.providers import ServerProvider
from uniadmission.tools.base import RunContext, Tool, ToolError
from uniadmission.tools.web import WEB_TOOLS

MAX_STEPS = 5
MAX_SECONDS = 25
MAX_PAGES = 5
SERVER_STEPS, SERVER_PAGES = 3, 3  # Máy chủ của người dùng đọc chậm và context nhỏ
PARAMS = GenerationParams(temperature=0.2, max_tokens=2048)


class research_web(Tool):
    """Giao cho agent tìm web một nhiệm vụ và nhận lại báo cáo kèm URL."""

    task: str = Field(min_length=1, description="Thông tin cần tìm, đủ tên trường, ngành, năm")

    @property
    def label(self) -> str:
        return "Tìm thêm thông tin trên mạng"

    async def run(self, ctx: RunContext) -> str:
        if ctx.web_tasks_left <= 0:
            raise ToolError("Đã hết số nhiệm vụ tìm web, hãy trả lời bằng thông tin đã có.")
        ctx.web_tasks_left -= 1
        steps, pages = (SERVER_STEPS, SERVER_PAGES) if isinstance(ctx.provider, ServerProvider) else (MAX_STEPS, MAX_PAGES)
        agent = Agent(
            name="Tìm web", prompt=prompts.web_researcher(), tools=WEB_TOOLS, max_steps=steps, params=PARAMS)
        # Dùng chung nguồn và tiến độ với agent điều phối, riêng kết quả tìm kiếm và số trang được đọc
        own = replace(ctx, question=self.task, web_results={}, pages_left=pages,
                      deadline=time.monotonic() + MAX_SECONDS * (ctx.provider.patience if ctx.provider else 1))
        return await agent.run([HumanMessage(self.task)], own)
