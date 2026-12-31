"""Khung chung của tool: agent gọi trực tiếp, MCP server đóng gói lại cho ứng dụng ngoài."""

import math
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel, PrivateAttr

from uniadmission.core.types import Source, Step, Usage
from uniadmission.llm.providers import LLMProvider


MAX_RESULT_CHARS = 40_000


class ToolError(Exception):
    """Lỗi mà model đọc được để đổi cách làm."""


@dataclass
class RunContext:
    """Trạng thái của một lần chạy, dùng chung cho mọi agent và tool tham gia trả lời một câu hỏi."""

    provider: LLMProvider | None = None  # Provider được gọi trước, đổi khi phải dùng dự phòng
    question: str = ""  # Điều đang cần tìm, để chọn phần nên giữ khi kết quả quá dài
    truncated: bool = False  # Câu trả lời bị dừng vì chạm giới hạn độ dài
    emit: Callable[[dict[str, Any]], None] = lambda event: None  # Báo tiến độ cho giao diện
    sources: list[Source] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    usage: dict[str, Usage] = field(default_factory=dict)  # Theo tên agent
    deadline: float = math.inf  # Theo time.monotonic(); quá giờ thì agent phải trả lời ngay
    web_tasks_left: int = 0  # Số nhiệm vụ còn được giao cho agent tìm web
    # Riêng cho từng nhiệm vụ tìm web: kết quả đã thấy (theo URL) và số trang còn được đọc
    web_results: dict[str, dict] = field(default_factory=dict)
    pages_left: int = 0

    def add_sources(self, sources: list[Source]) -> None:
        self.sources += [s for s in sources if s not in self.sources]

    def usage_of(self, agent: str) -> Usage:
        return self.usage.setdefault(agent, {"calls": 0, "measured": 0, "input": 0, "cached": 0, "output": 0})

    def start_step(self, agent: str, label: str) -> Step:
        step: Step = {"id": len(self.steps), "agent": agent, "label": label, "status": "running"}
        self.steps.append(step)
        self.emit({"type": "step", **step})
        return step

    def finish_step(self, step: Step, ok: bool) -> None:
        step["status"] = "done" if ok else "error"
        self.emit({"type": "step", **step})


class Tool(BaseModel):
    """Một tool: tên class là tên tool, docstring là mô tả, các field là tham số mà model phải điền."""

    # Số ký tự tối đa của kết quả; agent đặt lại theo chỗ còn trong context trước khi chạy
    _max_chars: int = PrivateAttr(MAX_RESULT_CHARS)

    @property
    def label(self) -> str:
        """Mô tả ngắn cho người dùng biết agent đang làm gì."""
        raise NotImplementedError

    async def run(self, ctx: RunContext) -> str:
        """Trả về kết quả dạng văn bản cho model đọc; ghi nguồn vào `ctx`."""
        raise NotImplementedError
