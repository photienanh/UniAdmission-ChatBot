"""Chạy hội thoại qua đúng agent của ứng dụng và ghi lại những gì model đã đọc, đã viết.

Dùng chung cho evaluate.py (chấm điểm) và generate.py (tạo dữ liệu), nên dữ liệu train khớp với lúc chạy thật.
"""

import hashlib
import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from types import SimpleNamespace

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from uniadmission.agents import prompts
from uniadmission.agents.orchestrator import SERVER_WEB_TASKS, UNIVERSITY_TOOLS, research_web, run_orchestrator
from uniadmission.core.types import Source
from uniadmission.llm import providers
from uniadmission.llm.providers import ServerProvider
from uniadmission.tools.base import RunContext

CONTEXT = 16_384  # Như max-model-len trong notebook deploy
ANSWERS_WITH_SOURCES = 2  # Như database/repositories/chats.py


@dataclass
class Turn:
    """Một câu hỏi và những gì agent điều phối đã làm để trả lời."""

    question: str
    answer: str = ""
    error: str = ""
    messages: list[dict] = field(default_factory=list)  # Cả hội thoại, gồm prompt, lời gọi tool và câu trả lời
    calls: list[dict] = field(default_factory=list)  # Các lời gọi tool của riêng câu này
    out_of_steps: bool = False
    truncated: bool = False
    seconds: float = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0


_current: ContextVar[Turn | None] = ContextVar("turn", default=None)  # None: không ghi gì
_stream = providers.stream


async def _recording_stream(messages, params, tools=(), tool_choice="auto", first=None):
    turn, reply = _current.get(), None
    async for provider, chunk in _stream(messages, params, tools, tool_choice, first):
        reply = chunk if reply is None else reply + chunk
        yield provider, chunk
    if turn is None:
        return
    if usage := reply and reply.usage_metadata:
        turn.input_tokens += usage["input_tokens"]
        turn.output_tokens += usage["output_tokens"]
        turn.cached_tokens += (usage.get("input_token_details") or {}).get("cache_read") or 0
    if UNIVERSITY_TOOLS[0] in tools:  # Agent điều phối, không phải agent tìm web
        turn.messages = [as_dict(m) for m in messages]
        turn.out_of_steps = tool_choice == "none"


providers.stream = _recording_stream


def as_dict(message: BaseMessage) -> dict:
    if isinstance(message, SystemMessage):
        return {"role": "system", "content": message.text}
    if isinstance(message, HumanMessage):
        return {"role": "user", "content": message.text}
    if isinstance(message, ToolMessage):
        return {"role": "tool", "content": message.text}
    assert isinstance(message, AIMessage)
    calls = [{"type": "function", "function": {"name": c["name"], "arguments": c["args"]}} for c in message.tool_calls]
    # Prompt yêu cầu không viết gì trước khi tra cứu xong, nên bỏ vài lời (thường là dòng trống) đi kèm lời gọi tool
    return {"role": "assistant", "content": "", "tool_calls": calls} if calls else {"role": "assistant", "content": message.text}


def tool_schemas() -> list[dict]:
    return [convert_to_openai_tool(t) for t in (*UNIVERSITY_TOOLS, research_web)]


def version() -> str:
    """Đổi khi prompt hoặc tool đổi: dữ liệu tạo từ hai phiên bản khác nhau không nên trộn vào một lần train."""
    prompt = prompts.orchestrator(True, SERVER_WEB_TASKS).replace(prompts._today(), "")
    return hashlib.sha256((prompt + json.dumps(tool_schemas(), sort_keys=True)).encode()).hexdigest()[:10]


def api_provider(name: str) -> ServerProvider:
    """Model API nhưng chạy như một máy chủ có context nhỏ, để kết quả tra cứu dài đúng bằng lúc chạy Qwen."""
    p = providers.PROVIDERS[name]
    assert p.api_key, f"Chưa có API key của {name} trong .env"
    return ServerProvider(id="server", label=p.label, model=p.model, base_url=p.base_url,
                          chat_kwargs=p.chat_kwargs, context=CONTEXT, key=p.api_key)


def server(url: str, model: str, key: str) -> ServerProvider:
    """vLLM trên Kaggle, Colab."""
    kwargs = {"use_responses_api": False, "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
    return ServerProvider(id="server", label=model, model=model, base_url=url.rstrip("/"),
                          chat_kwargs=kwargs, context=CONTEXT, key=key)


async def run_conversation(provider: ServerProvider, questions: list[str]) -> list[Turn]:
    """Hỏi lần lượt từng câu. Dừng ở câu đầu tiên bị lỗi."""
    history: list[SimpleNamespace] = []
    answers: list[list[Source]] = []
    turns = []
    for question in questions:
        turn = Turn(question)
        turns.append(turn)
        _current.set(turn)
        ctx, started = RunContext(provider), time.monotonic()
        known = [source for sources in answers[-ANSWERS_WITH_SOURCES:] for source in sources]
        try:
            turn.answer = await run_orchestrator(question, history, ctx, known=known)
        except Exception as exc:
            turn.error = f"{type(exc).__name__}: {str(exc)[:300]}"
            break
        finally:
            turn.seconds = round(time.monotonic() - started, 1)
        turn.truncated = ctx.truncated
        last_user = max(i for i, m in enumerate(turn.messages) if m["role"] == "user" and m["content"] != prompts.OUT_OF_STEPS)
        turn.calls = [c["function"] for m in turn.messages[last_user:] for c in m.get("tool_calls", [])]
        turn.messages.append({"role": "assistant", "content": turn.answer})
        history += [SimpleNamespace(role="user", text=question), SimpleNamespace(role="bot", text=turn.answer)]
        if ctx.sources:
            answers.append(ctx.sources)
    return turns
