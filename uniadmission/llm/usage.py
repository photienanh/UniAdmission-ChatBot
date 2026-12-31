"""Cộng số token và số tiền của từng lượt gọi LLM."""

from langchain_core.messages import AIMessage

from uniadmission.core.types import Usage
from uniadmission.llm.providers import LLMProvider


def new_usage() -> Usage:
    return {"calls": 0, "measured": 0, "input": 0, "cached": 0, "output": 0, "cost": 0.0}


def add_reply(used: Usage, provider: LLMProvider, reply: AIMessage) -> None:
    """Lượt không báo số token thì bỏ qua."""
    if not (usage := reply.usage_metadata):
        return
    details = usage.get("input_token_details") or {}
    cached = details.get("cache_read") or 0
    used["measured"] += 1
    used["input"] += usage["input_tokens"]
    used["cached"] += cached
    used["output"] += usage["output_tokens"]
    # OpenRouter báo số tiền thật đã trừ; nơi khác thì tính theo bảng giá
    metadata = reply.response_metadata
    cost = metadata.get("cost", (metadata.get("token_usage") or {}).get("cost"))
    if cost is None:
        cost = provider.price(usage["input_tokens"], cached, usage["output_tokens"], details.get("cache_creation") or 0)
    used["cost"] = None if cost is None or used["cost"] is None else round(used["cost"] + cost, 9)


def total_cost(usage: dict[str, Usage]) -> float | None:
    """Tổng phần biết giá; None nếu không phần nào biết. Số token lưu từ trước khi có giá thì không có `cost`."""
    known = [used["cost"] for used in usage.values() if used.get("cost") is not None]
    return round(sum(known), 9) if known else None
