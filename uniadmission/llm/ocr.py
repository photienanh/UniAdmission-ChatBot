"""Đọc chữ trong ảnh trang tài liệu bằng DeepSeek V4.1 Flash.

Đã so trên 4 trang scan có bảng điểm chuẩn, chỉ tiêu (12/2026): model này không sai số nào; qua OpenRouter rẻ hơn gọi thẳng
khoảng 3 lần. Gemma 4 26B và DeepSeek V4 Flash Vision đọc sai số hoặc tổ hợp môn; API OCR của DeepSeek làm hỏng tên cột.
"""

import base64
import logging

from langchain_core.messages import HumanMessage

from uniadmission.core.types import GenerationParams, Usage
from uniadmission.llm.providers import PROVIDERS, LLMProvider

logger = logging.getLogger(__name__)

ORDER = ("openrouter", "deepseek")  # Nơi gọi trước đứng đầu
PARAMS = GenerationParams(temperature=0, max_tokens=8192)
SECONDS = 15  # Cho một trang ở mỗi nơi; bình thường 3-8 giây
CUT = "(Trang này dài quá nên chưa đọc hết)"
PROMPT = (
    "Chép lại nguyên văn toàn bộ chữ trong ảnh trang tài liệu này. Bảng thì viết dạng bảng Markdown, đủ mọi dòng và mọi cột, "
    "mỗi dòng của bảng gốc là một dòng. Chỗ nào không đọc được thì ghi [?], không đoán. Chỉ trả về nội dung, không giải thích.")


def providers() -> list[LLMProvider]:
    return [PROVIDERS[name] for name in ORDER if PROVIDERS[name].api_key]


async def read_page(jpeg: bytes, used: Usage) -> str:
    """Chữ trong một trang, cộng số token vào `used`. Ném lỗi của nơi gọi cuối cùng nếu không nơi nào đọc được."""
    image = f"data:image/jpeg;base64,{base64.b64encode(jpeg).decode()}"
    message = HumanMessage([{"type": "text", "text": PROMPT}, {"type": "image_url", "image_url": {"url": image}}])
    error: Exception = RuntimeError("Chưa có API key để đọc ảnh")
    for provider in providers():
        used["calls"] += 1
        try:
            reply = await provider.build(PARAMS, timeout=SECONDS, max_retries=0).ainvoke([message])
        except Exception as exc:
            logger.warning("%s không đọc được ảnh: %s", provider.id, exc)
            error = exc
            continue
        if usage := reply.usage_metadata:
            used["measured"] += 1
            used["input"] += usage["input_tokens"]
            used["cached"] += (usage.get("input_token_details") or {}).get("cache_read") or 0
            used["output"] += usage["output_tokens"]
        text = str(reply.text).strip()
        if text:
            return f"{text}\n{CUT}" if reply.response_metadata.get("finish_reason") == "length" else text
        error = RuntimeError(f"{provider.id} trả về trang rỗng")
    raise error
