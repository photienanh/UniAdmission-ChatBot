"""Luồng một câu hỏi: chạy agent, phát sự kiện cho giao diện trong lúc chạy, rồi lưu lại."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from uniadmission.agents.orchestrator import run_orchestrator
from uniadmission.core.types import Ending, ModelInfo
from uniadmission.database.repositories import chats
from uniadmission.llm import providers
from uniadmission.llm.providers import LLMProvider, ServerProvider
from uniadmission.services import model_servers
from uniadmission.tools.base import RunContext

logger = logging.getLogger(__name__)

AGENT_TIMEOUT = 150  # Chốt chặn cuối; bình thường agent tự dừng theo giới hạn của nó
MODEL_ERROR = "Xin lỗi, hiện không gọi được mô hình. Vui lòng thử lại sau."

_running: set[asyncio.Task] = set()


def list_models() -> list[ModelInfo]:
    return [{"id": p.model_id, "name": p.label} for p in providers.available_providers()]


async def find_provider(user_id: str, model_id: str) -> LLMProvider | None:
    """None nếu model không có hoặc máy chủ của nó không hoạt động."""
    return providers.find_provider(model_id) or await model_servers.find_provider(user_id, model_id)


async def answer(
    user_id: str, session_id: str | None, question: str, provider: LLMProvider,
) -> AsyncIterator[dict[str, Any]]:
    """Các sự kiện, theo thứ tự xảy ra. Người gọi phải kiểm tra trước quyền trên `session_id`.

    - start: session_id
    - step: id, agent, label, status - một việc của agent bắt đầu hoặc kết thúc
    - text: text - đoạn tiếp theo của câu trả lời
    - discard: bỏ phần chữ đã gửi, agent còn tra cứu tiếp
    - done: model_id, sources, ended ("length" nếu câu trả lời bị cụt); hoặc error: message
    """
    events: asyncio.Queue[dict | None] = asyncio.Queue()
    task = asyncio.create_task(_run(user_id, session_id, question, provider, events.put_nowait))
    _running.add(task)  # Sau khi bị dừng, task còn phải lưu phần đã viết nên không được để bị thu hồi
    task.add_done_callback(_running.discard)
    task.add_done_callback(lambda _: events.put_nowait(None))
    try:
        while (event := await events.get()) is not None:
            yield event
    finally:
        task.cancel()  # Người dùng bấm dừng hoặc đóng trang thì dừng agent


async def _run(user_id: str, session_id: str | None, question: str, provider: LLMProvider, emit) -> None:
    asked_at = datetime.now(timezone.utc)
    ctx = RunContext(provider, emit)
    written: list[str] = []  # Phần người dùng đã thấy, để lưu lại nếu họ bấm dừng

    def on_text(part: str) -> None:
        written.append(part)
        emit({"type": "text", "text": part})

    def on_event(event: dict) -> None:
        if event["type"] == "discard":
            written.clear()
        emit(event)

    async def save(text: str, ended: Ending) -> None:
        # ctx.provider có thể là provider dự phòng
        await chats.add_exchange(
            session_id, question, text, ctx.provider.model_id, ctx.sources, ctx.steps, asked_at, ended,
            ctx.usage)

    ctx.emit = on_event
    try:
        history, known = await chats.get_history(session_id) if session_id else ([], [])
        session_id = session_id or await chats.create_session(user_id, question)
        emit({"type": "start", "session_id": session_id})
        async with asyncio.timeout(AGENT_TIMEOUT * provider.patience):
            text = await run_orchestrator(question, history, ctx, on_text, known)
        ended = "length" if ctx.truncated else ""
        await save(text, ended)
        emit({"type": "done", "model_id": ctx.provider.model_id, "sources": ctx.sources, "ended": ended})
    except asyncio.CancelledError:
        if session_id:
            await save("".join(written), "stopped")
        raise
    except Exception as exc:
        logger.exception("Lỗi khi trả lời")
        on_server = isinstance(provider, ServerProvider)
        emit({"type": "error", "message": model_servers.explain(exc) if on_server else MODEL_ERROR})
