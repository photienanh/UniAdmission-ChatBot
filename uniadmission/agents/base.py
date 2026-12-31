"""Vòng lặp của agent: gọi LLM → chạy tool → đưa kết quả cho LLM, tới khi LLM trả lời. Luồng tìm web dùng `ask_once`."""

import asyncio
import json
import logging
import time
from contextlib import aclosing
from dataclasses import dataclass
from typing import Callable

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, SystemMessage, ToolCall, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import ValidationError

from uniadmission.agents import prompts
from uniadmission.agents.history import cut
from uniadmission.core.types import GenerationParams, Usage
from uniadmission.llm import providers
from uniadmission.tools.base import MAX_RESULT_CHARS, RunContext, Tool, ToolError

logger = logging.getLogger(__name__)

MAX_CALLS_PER_STEP = 8
# Tiếng Việt và bảng số liệu tốn khoảng 1,9-2,4 ký tự mỗi token (đo bằng tokenizer của Qwen3)
CHARS_PER_TOKEN = 1.8
MARGIN = 256  # Token cho khung tin nhắn mà máy chủ tự thêm
ANSWER_SHARE = 8  # Luôn chừa ít nhất 1/8 context cho câu trả lời
MIN_ANSWER = 256
MIN_RESULT = 400
# Chốt chặn cho máy chủ của người dùng không tôn trọng max_tokens; câu trả lời thật ngắn hơn nhiều
MAX_REPLY_CHARS = 100_000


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
        """Trả về câu trả lời cuối; `ctx.truncated` cho biết nó có bị cụt không. `on_text` nhận chữ ngay khi LLM viết ra."""
        context = ctx.provider.context if ctx.provider else None
        conversation = [SystemMessage(self.prompt), *messages]
        # Số token còn lại cho các lượt sau và câu trả lời: ban đầu ước lượng, sau mỗi lượt lấy số thật máy chủ báo về
        left = context and self._free(context) - _tokens(messages)
        for step in range(self.max_steps + 1):
            # Chỗ còn lại không đủ cho một kết quả tool có ích thì tra thêm cũng vô nghĩa
            full = context and left < context // ANSWER_SHARE + MIN_RESULT
            must_answer = step == self.max_steps or time.monotonic() > ctx.deadline or full
            if must_answer:
                conversation.append(HumanMessage(prompts.OUT_OF_STEPS))

            params = self.params
            if context:
                params = params.model_copy(update={"max_tokens": max(MIN_ANSWER, min(params.max_tokens, left))})
            reply, room = None, MAX_REPLY_CHARS
            used = ctx.usage_of(self.name)
            used["calls"] += 1
            async with aclosing(providers.stream(
                conversation, params, self.tools, "none" if must_answer else "auto", ctx.provider,
            )) as chunks:
                async for provider, chunk in chunks:
                    ctx.provider = provider  # Các lượt sau dùng tiếp provider đang chạy được
                    size = len(chunk.text) + sum(len(c["args"] or "") for c in chunk.tool_call_chunks)
                    if size > room:
                        chunk = AIMessageChunk(str(chunk.text)[:room])
                    room -= size
                    reply = chunk if reply is None else reply + chunk
                    if on_text and chunk.text:
                        on_text(str(chunk.text))
                    if room < 0:
                        break

            usage = reply.usage_metadata
            _count(used, reply)
            text = str(reply.text)
            calls = [*reply.tool_calls, *reply.invalid_tool_calls]
            ctx.truncated = room < 0 or _hit_limit(reply)
            if must_answer or not calls or room < 0:
                return text
            if on_text and text:
                # LLM viết vài lời rồi mới gọi tool: đó không phải câu trả lời
                ctx.emit({"type": "discard"})

            calls = [ToolCall(name=c["name"] or "", args=c["args"] if isinstance(c["args"], dict) else {},
                              id=c["id"]) for c in calls[:MAX_CALLS_PER_STEP]]
            # Tạo message mới thay vì dùng lại `reply`: provider khác không hiểu các trường riêng trong đó
            conversation.append(AIMessage(text, tool_calls=calls))
            limit = MAX_RESULT_CHARS
            if context:
                if usage and usage["input_tokens"]:
                    left = context - usage["input_tokens"] - usage["output_tokens"] - MARGIN
                else:
                    left -= _tokens([reply]) + len(json.dumps([c["args"] for c in calls], ensure_ascii=False))
                # Mỗi lượt dùng tối đa 60% chỗ còn lại. Phần đã gửi thì không động tới, để máy chủ dùng lại
                # được bộ nhớ đệm của các lượt trước
                room = max(0, left - context // ANSWER_SHARE) * CHARS_PER_TOKEN
                limit = min(limit, int(room * 0.6) // len(calls))
            results = await asyncio.gather(*(self._call_tool(call, ctx, limit) for call in calls))
            if context:
                left -= _tokens(results)
            conversation += results
        raise AssertionError("Vòng lặp luôn kết thúc ở lượt cuối")

    def _free(self, context: int) -> int:
        """Số token còn lại sau khi trừ prompt và mô tả tool."""
        schemas = sum(len(json.dumps(convert_to_openai_tool(t), ensure_ascii=False)) for t in self.tools)
        return context - MARGIN - int((len(self.prompt) + schemas) / CHARS_PER_TOKEN)

    def room(self, context: int) -> int:
        """Số ký tự dành được cho hội thoại và kết quả tool, đã chừa chỗ cho câu trả lời."""
        return max(0, int((self._free(context) - context // ANSWER_SHARE) * CHARS_PER_TOKEN))

    async def _call_tool(self, call: ToolCall, ctx: RunContext, limit: int) -> ToolMessage:
        """Chạy một tool. Lỗi được trả về cho LLM để nó đổi cách làm."""
        tool_class = next((t for t in self.tools if t.__name__ == call["name"]), None)
        try:
            if tool_class is None:
                raise ToolError(f"Không có tool '{call['name']}'.")
            tool = tool_class(**call["args"])
            tool._max_chars = limit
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
        return ToolMessage(cut(result, limit), tool_call_id=call["id"], status="success" if ok else "error")


async def ask_once(name: str, messages: list[BaseMessage], params: GenerationParams, ctx: RunContext) -> str:
    """Gọi LLM đúng một lượt, không có tool. `name` là tên agent trong thống kê token."""
    used = ctx.usage_of(name)
    used["calls"] += 1
    reply, room = None, MAX_REPLY_CHARS
    async with aclosing(providers.stream(messages, params, first=ctx.provider)) as chunks:
        async for provider, chunk in chunks:
            ctx.provider = provider
            reply = chunk if reply is None else reply + chunk
            room -= len(chunk.text)
            if room < 0:
                break
    _count(used, reply)
    return str(reply.text)[:MAX_REPLY_CHARS]


def _count(used: Usage, reply: AIMessageChunk) -> None:
    if usage := reply.usage_metadata:
        used["measured"] += 1
        used["input"] += usage["input_tokens"]
        used["cached"] += (usage.get("input_token_details") or {}).get("cache_read") or 0
        used["output"] += usage["output_tokens"]


def _tokens(messages: list[BaseMessage]) -> int:
    return sum(int(len(m.text) / CHARS_PER_TOKEN) + 10 for m in messages)


def _hit_limit(reply: AIMessageChunk) -> bool:
    """LLM bị ngắt vì hết số token cho phép: Chat Completions báo `finish_reason`, Responses API báo `status`."""
    details = reply.response_metadata
    return details.get("finish_reason") == "length" or details.get("status") == "incomplete"
