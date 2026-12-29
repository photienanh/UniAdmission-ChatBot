"""Vòng lặp chung của mọi agent: gọi LLM → chạy tool → đưa kết quả cho LLM, tới khi LLM trả lời."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolCall, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ValidationError

from uniadmission.agents import prompts
from uniadmission.core.types import GenerationParams
from uniadmission.llm import providers
from uniadmission.tools.base import RunContext, Tool, ToolError

logger = logging.getLogger(__name__)

MAX_CALLS_PER_STEP = 8
MAX_RESULT_CHARS = 40_000
# Tiếng Việt và bảng số liệu tốn khoảng 1,9-2,4 ký tự mỗi token (đo bằng tokenizer của Qwen3)
CHARS_PER_TOKEN = 1.8
CUT = "\n[Đã cắt bớt vì quá dài]"


@dataclass(frozen=True)
class Agent:
    name: str  # Tên hiển thị cho người dùng
    prompt: str
    tools: tuple[type[Tool], ...]
    max_steps: int  # Số lượt gọi tool tối đa trước khi buộc phải trả lời
    params: GenerationParams

    async def run(
        self, messages: list[BaseMessage], ctx: RunContext, on_text: Callable[[str], None] | None = None,
    ) -> str:
        """Trả về câu trả lời cuối. `on_text` nhận chữ ngay khi LLM viết ra."""
        params, room = self.params, None
        if ctx.provider and ctx.provider.context:
            params = params.model_copy(update={"max_tokens": min(params.max_tokens, ctx.provider.context // 8)})
            room = self._room(ctx.provider.context - params.max_tokens)
            messages = _recent(messages, room // 4)
            room -= sum(len(m.text) for m in messages)
        conversation = [SystemMessage(self.prompt), *messages]
        for step in range(self.max_steps + 1):
            must_answer = step == self.max_steps or time.monotonic() > ctx.deadline
            if must_answer:
                conversation.append(HumanMessage(prompts.OUT_OF_STEPS))

            reply = None
            async for provider, chunk in providers.stream(
                conversation, params, self.tools, "none" if must_answer else "auto", ctx.provider,
            ):
                ctx.provider = provider  # Các lượt sau dùng tiếp provider đang chạy được
                reply = chunk if reply is None else reply + chunk
                if on_text and chunk.text:
                    on_text(str(chunk.text))

            text = str(reply.text)
            calls = [*reply.tool_calls, *reply.invalid_tool_calls]
            if must_answer or not calls:
                return text
            if on_text and text:
                # LLM viết vài lời rồi mới gọi tool: đó không phải câu trả lời
                ctx.emit({"type": "discard"})

            calls = [ToolCall(name=c["name"] or "", args=c["args"] if isinstance(c["args"], dict) else {},
                              id=c["id"]) for c in calls[:MAX_CALLS_PER_STEP]]
            # Tạo message mới thay vì dùng lại `reply`: provider khác không hiểu các trường riêng trong đó
            conversation.append(AIMessage(text, tool_calls=calls))
            results = await asyncio.gather(*(self._call_tool(call, ctx) for call in calls))
            if room is not None:
                # Mỗi lượt dùng tối đa 60% chỗ còn lại. Chỉ cắt kết quả mới, không động tới phần đã gửi,
                # để máy chủ dùng lại được bộ nhớ đệm của các lượt trước
                share = max(0, int(room * 0.6)) // len(results)
                for message in results:
                    message.content = _cut(message.content, share)
                room -= sum(len(m.content) for m in results)
            conversation += results
        raise AssertionError("Vòng lặp luôn kết thúc ở lượt cuối")

    def _room(self, tokens: int) -> int:
        """Số ký tự còn lại cho hội thoại và kết quả tool, sau khi trừ prompt và mô tả tool."""
        schemas = sum(len(json.dumps(convert_to_openai_tool(t), ensure_ascii=False)) for t in self.tools)
        return max(0, int(tokens * CHARS_PER_TOKEN) - len(self.prompt) - schemas)

    async def _call_tool(self, call: ToolCall, ctx: RunContext) -> ToolMessage:
        """Chạy một tool. Lỗi được trả về cho LLM để nó đổi cách làm."""
        tool_class = next((t for t in self.tools if t.__name__ == call["name"]), None)
        try:
            if tool_class is None:
                raise ToolError(f"Không có tool '{call['name']}'.")
            tool = tool_class(**call["args"])
        except ToolError as exc:
            return ToolMessage(str(exc), tool_call_id=call["id"], status="error")
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return ToolMessage(f"Tham số không hợp lệ: {problems}", tool_call_id=call["id"], status="error")

        shown = ctx.start_step(self.name, tool.label)
        ok = False
        try:
            result = await tool.run(ctx)
            ok = True
        except ToolError as exc:
            result = str(exc)
        except Exception:
            logger.exception("Tool %s lỗi", call["name"])
            result = "Công cụ gặp lỗi, hãy thử cách khác."
        finally:
            ctx.finish_step(shown, ok)
        return ToolMessage(result[:MAX_RESULT_CHARS], tool_call_id=call["id"], status="success" if ok else "error")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:max(0, limit - len(CUT))] + CUT


def _recent(messages: list[BaseMessage], limit: int) -> list[BaseMessage]:
    """Giữ câu hỏi cuối và những tin nhắn gần nhất trước đó, tổng cộng không quá `limit` ký tự."""
    *past, question = messages
    kept: list[BaseMessage] = []
    for message in reversed(past):
        limit -= len(message.text)
        if limit < 0:
            break
        kept.append(message)
    return [*reversed(kept), question]
