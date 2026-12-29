"""Cấu hình LLM tập trung: mỗi provider dùng đúng một model.

Model người dùng chọn được gọi trước; các provider khác có API key là dự phòng.
"""

import logging
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, ClassVar, Sequence

from langchain_core.messages import AIMessageChunk
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from uniadmission.core.config import settings
from uniadmission.core.types import GenerationParams

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LLMProvider:
    id: str
    label: str
    model: str
    base_url: str
    # Reasoning được tắt ở mọi provider để câu trả lời bắt đầu chạy ngay
    chat_kwargs: dict[str, Any] = field(default_factory=dict)
    context: int | None = None  # Số token tối đa, None nếu lớn hơn hẳn mức agent dùng tới
    patience: ClassVar[int] = 1  # Nhân với các giới hạn thời gian của agent

    @property
    def api_key(self) -> str:
        return getattr(settings, f"{self.id}_api_key").strip()

    @property
    def model_id(self) -> str:
        """ID gửi cho giao diện và lưu cùng tin nhắn."""
        return f"{self.id}:{self.model}"

    def build(self, params: GenerationParams | None = None, **kwargs) -> ChatOpenAI:
        options = {**self.chat_kwargs, "max_retries": 1, "timeout": 120, **kwargs}
        if params and options["use_responses_api"]:
            # GPT-6 Luna không nhận temperature và top_p
            options["max_tokens"] = params.max_tokens
        elif params:
            options.update(temperature=params.temperature, top_p=params.top_p)
            # ChatOpenAI đổi max_tokens thành max_completion_tokens, tên mà DeepSeek không có
            options["extra_body"] = {**options["extra_body"], "max_tokens": params.max_tokens}
        return ChatOpenAI(model=self.model, base_url=self.base_url, api_key=self.api_key, **options)


@dataclass(frozen=True)
class ServerProvider(LLMProvider):
    """Model trên máy chủ mà người dùng tự kết nối, xem services/model_servers.py."""

    key: str = ""
    patience: ClassVar[int] = 2  # GPU miễn phí chậm hơn API nhiều

    @property
    def api_key(self) -> str:
        return self.key or "none"  # Thư viện OpenAI bắt buộc phải có key

    def build(self, params: GenerationParams | None = None, **kwargs) -> ChatOpenAI:
        # Số token thật của mỗi lượt cho agent biết context còn bao nhiêu chỗ
        return super().build(params, **{"stream_usage": True, **kwargs})


# Thứ tự khai báo cũng là thứ tự dự phòng
PROVIDERS: dict[str, LLMProvider] = {
    p.id: p
    for p in (
        LLMProvider(
            id="openai",
            label="GPT-6 Luna",
            model="gpt-6-luna",
            base_url="https://api.openai.com/v1",
            chat_kwargs={"use_responses_api": True, "reasoning": {"effort": "none"}},
        ),
        LLMProvider(
            id="openrouter",
            label="DeepSeek V4.1 Flash (OpenRouter)",
            model="deepseek/deepseek-v4.1-flash-1214",
            base_url="https://openrouter.ai/api/v1",
            chat_kwargs={"use_responses_api": False, "extra_body": {"reasoning": {"enabled": False}}},
        ),
        LLMProvider(
            id="deepseek",
            label="DeepSeek V4.1 Flash",
            # Tên API của DeepSeek-V4.1-Flash-1214
            model="deepseek-flash",
            base_url="https://api.deepseek.com",
            chat_kwargs={"use_responses_api": False, "extra_body": {"thinking": {"type": "disabled"}}},
        ),
    )
}

if settings.llm_provider not in PROVIDERS:
    raise ValueError(f"LLM_PROVIDER '{settings.llm_provider}' không hợp lệ. Chọn một trong: {', '.join(PROVIDERS)}.")


def available_providers(first: str | None = None) -> list[LLMProvider]:
    """Các provider có API key; `first` (mặc định LLM_PROVIDER) đứng đầu."""
    first = first or settings.llm_provider
    ordered = sorted(PROVIDERS.values(), key=lambda p: p.id != first)
    return [p for p in ordered if p.api_key]


def find_provider(model_id: str) -> LLMProvider | None:
    return next((p for p in available_providers() if p.model_id == model_id), None)


async def stream(
    messages: list, params: GenerationParams, tools: Sequence[type[BaseModel]] = (),
    tool_choice: str = "auto", first: LLMProvider | None = None,
) -> AsyncIterator[tuple[LLMProvider, AIMessageChunk]]:
    """Gọi LLM một lượt và stream kết quả (chữ và lời gọi tool).

    Chỉ chuyển sang provider kế tiếp khi provider trước chưa trả về gì. Máy chủ của người dùng
    không có dự phòng: họ đã chọn nó thì không âm thầm gửi hội thoại sang API khác.
    """
    error: Exception = RuntimeError("Chưa có API key cho LLM nào")
    chain = [first] if isinstance(first, ServerProvider) else available_providers(first and first.id)
    for provider in chain:
        started = False
        try:
            model = provider.build(params)
            if tools:
                model = model.bind_tools(list(tools), tool_choice=tool_choice)
            async for chunk in model.astream(messages):
                started = started or bool(chunk.text or chunk.tool_call_chunks)
                yield provider, chunk
            if started:
                return
            error = RuntimeError(f"{provider.id} trả về câu trả lời rỗng")
        except Exception as exc:
            if started:
                raise
            error = exc
        logger.warning("%s lỗi: %s", provider.id, error)
    raise error
