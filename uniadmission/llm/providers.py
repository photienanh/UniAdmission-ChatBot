"""Cấu hình LLM tập trung: mỗi provider dùng đúng một model.

Model người dùng chọn được gọi trước; các provider khác có API key là dự phòng.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, ClassVar, Sequence

from langchain_core.messages import AIMessageChunk
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from uniadmission.core.config import settings
from uniadmission.core.types import GenerationParams

logger = logging.getLogger(__name__)


class _ChatOpenAI(ChatOpenAI):
    """Giữ lại số tiền mà OpenRouter báo trong lúc stream; thư viện chỉ lấy số token."""

    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        result = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        cost = (chunk.get("usage") or {}).get("cost")
        if result is not None and cost is not None:
            result.message.response_metadata["cost"] = cost
        return result


@dataclass(frozen=True)
class Prices:
    """USD mỗi triệu token."""

    input: float
    cached: float
    output: float
    cache_write: float = 0  # Phần input được ghi vào cache; 0 là tính như input thường
    peak: int = 1  # Nhân lên trong giờ cao điểm của DeepSeek


def _deepseek_peak(now: datetime) -> bool:
    """Giờ UTC, thứ Hai đến thứ Sáu. Ngày lễ Trung Quốc không có giờ cao điểm nhưng ở đây vẫn tính, nên hơi dư."""
    return now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)


@dataclass(frozen=True)
class LLMProvider:
    id: str
    label: str
    model: str
    base_url: str
    # Reasoning được tắt ở mọi provider để câu trả lời bắt đầu chạy ngay
    chat_kwargs: dict[str, Any] = field(default_factory=dict)
    context: int | None = None  # Số token tối đa, None nếu lớn hơn hẳn mức agent dùng tới
    prices: Prices | None = None  # None nếu không rõ, hoặc nơi gọi tự báo số tiền
    patience: ClassVar[int] = 1  # Nhân với các giới hạn thời gian của agent

    @property
    def api_key(self) -> str:
        return getattr(settings, f"{self.id}_api_key").strip()

    @property
    def model_id(self) -> str:
        """ID gửi cho giao diện và lưu cùng tin nhắn."""
        return f"{self.id}:{self.model}"

    def price(self, input_tokens: int, cached: int, output: int, cache_write: int = 0) -> float | None:
        """Số tiền (USD) nếu gọi ngay lúc này. `input_tokens` gồm cả phần cache."""
        if not (p := self.prices):
            return None
        total = ((input_tokens - cached - cache_write) * p.input + cached * p.cached
                 + cache_write * (p.cache_write or p.input) + output * p.output) / 1e6
        return total * (p.peak if _deepseek_peak(datetime.now(timezone.utc)) else 1)

    def build(self, params: GenerationParams | None = None, **kwargs) -> ChatOpenAI:
        options = {**self.chat_kwargs, "max_retries": 1, "timeout": 120, **kwargs}
        if params and options["use_responses_api"]:
            # GPT-6 Luna không nhận temperature và top_p
            options["max_tokens"] = params.max_tokens
        elif params:
            options.update(temperature=params.temperature, top_p=params.top_p)
            # ChatOpenAI đổi max_tokens thành max_completion_tokens, tên mà DeepSeek không có
            options["extra_body"] = {**options["extra_body"], "max_tokens": params.max_tokens}
        # Chat Completions chỉ báo số token khi stream nếu được yêu cầu; Responses API thì luôn báo
        if not options["use_responses_api"]:
            options.setdefault("stream_usage", True)
        return _ChatOpenAI(model=self.model, base_url=self.base_url, api_key=self.api_key, **options)


@dataclass(frozen=True)
class ServerProvider(LLMProvider):
    """Model trên máy chủ mà người dùng tự kết nối, xem services/model_servers.py."""

    key: str = ""
    patience: ClassVar[int] = 2  # GPU miễn phí chậm hơn API nhiều

    @property
    def api_key(self) -> str:
        return self.key or "none"  # Thư viện OpenAI bắt buộc phải có key


# Thứ tự khai báo cũng là thứ tự dự phòng. Giá xem ngày 31/12/2026, đổi thì sửa ở đây:
# https://developers.openai.com/api/docs/pricing và https://api-docs.deepseek.com/quick_start/pricing
PROVIDERS: dict[str, LLMProvider] = {
    p.id: p
    for p in (
        LLMProvider(
            id="openai",
            label="GPT-6 Luna",
            model="gpt-6-luna",
            base_url="https://api.openai.com/v1",
            chat_kwargs={"use_responses_api": True, "reasoning": {"effort": "none"}},
            # Lượt gọi trên 272.000 token đắt hơn, nhưng agent không dùng tới mức đó
            prices=Prices(input=0.10, cached=0.01, output=0.50, cache_write=0.125),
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
            prices=Prices(input=0.15, cached=0.003, output=0.60, peak=2),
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
