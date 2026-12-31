"""Hội thoại và tin nhắn. Mọi hàm nhận user_id đều chỉ thấy dữ liệu của người đó."""

from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from sqlalchemy import Row, delete, exists, func, select, update

from uniadmission.core.types import Ending, Source, Step, Usage
from uniadmission.database.connection import session
from uniadmission.database.models import ChatMessage, ChatSession
from uniadmission.llm.usage import total_cost

TITLE_LENGTH = 50
ANSWERS_WITH_SOURCES = 2


async def create_session(user_id: str, question: str) -> str:
    async with session() as db:
        chat = ChatSession(user_id=user_id, title=question[:TITLE_LENGTH])
        db.add(chat)
        await db.flush()
        return chat.id


async def get_session(session_id: str, user_id: str) -> ChatSession | None:
    async with session() as db:
        return await db.scalar(
            select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id))


async def list_sessions(user_id: str) -> list[ChatSession]:
    """Mới nhất trước. Bỏ qua phiên chưa có tin nhắn (model lỗi ngay ở câu hỏi đầu tiên)."""
    async with session() as db:
        return list(await db.scalars(
            select(ChatSession)
            .where(ChatSession.user_id == user_id, exists().where(ChatMessage.session_id == ChatSession.id))
            .order_by(ChatSession.updated_at.desc())
        ))


async def list_messages(session_id: str) -> list[ChatMessage]:
    async with session() as db:
        return list(await db.scalars(
            select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at)))


async def get_history(session_id: str) -> tuple[Sequence[Row], list[Source]]:
    """Mọi tin nhắn (role, text) và các nguồn đã tra trong vài câu trả lời gần nhất, cũ trước mới sau."""
    sent = ChatMessage.session_id == session_id
    async with session() as db:
        messages = (await db.execute(
            select(ChatMessage.role, ChatMessage.text).where(sent).order_by(ChatMessage.created_at))).all()
        sources = await db.scalars(
            select(ChatMessage.sources).where(sent, func.jsonb_array_length(ChatMessage.sources) > 0)
            .order_by(ChatMessage.created_at.desc()).limit(ANSWERS_WITH_SOURCES))
        return messages, [source for answer in list(sources)[::-1] for source in answer]


def _without_nul(value: Any) -> Any:
    """Bỏ ký tự NUL mà PostgreSQL không lưu được: model và trang web đều có thể trả về nó."""
    if isinstance(value, str):
        return value.replace("\0", "")
    if isinstance(value, dict):
        return {key: _without_nul(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_nul(item) for item in value]
    return value


async def add_exchange(
    session_id: str, question: str, answer: str, model_id: str,
    sources: list[Source], steps: list[Step], asked_at: datetime, ended: Ending = "",
    usage: dict[str, Usage] = {},
) -> None:
    """Lưu một cặp câu hỏi và câu trả lời."""
    answered_at = datetime.now(timezone.utc)
    common = {"session_id": session_id, "model_id": model_id}
    async with session() as db:
        db.add_all([
            ChatMessage(role="user", text=question, created_at=asked_at, **common),
            ChatMessage(role="bot", text=_without_nul(answer), sources=_without_nul(sources),
                        steps=_without_nul(steps), usage=usage, cost_usd=total_cost(usage), created_at=answered_at,
                        params={"ended": ended} if ended else {}, **common),
        ])
        await db.execute(update(ChatSession).where(ChatSession.id == session_id).values(updated_at=answered_at))


async def list_usage(days: int) -> list[tuple[str, dict[str, Usage], list[Step]]]:
    """Model, số token và các bước của mọi câu trả lời có ghi số token trong `days` ngày gần nhất."""
    async with session() as db:
        rows = await db.execute(
            select(ChatMessage.model_id, ChatMessage.usage, ChatMessage.steps)
            .where(ChatMessage.usage != {}, ChatMessage.created_at > datetime.now(timezone.utc) - timedelta(days=days)))
        return [tuple(row) for row in rows]


async def delete_session(session_id: str, user_id: str) -> bool:
    async with session() as db:
        result = await db.execute(
            delete(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == user_id))
        return result.rowcount > 0
