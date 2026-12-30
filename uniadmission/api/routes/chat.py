"""Chat và lịch sử hội thoại."""

import json
from contextlib import aclosing
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from uniadmission.api import limits
from uniadmission.api.deps import CurrentUser, reply
from uniadmission.api.schemas import ChatRequest, SessionMessages, SessionOut
from uniadmission.core.types import ModelInfo
from uniadmission.database.models import ChatSession
from uniadmission.database.repositories import chats
from uniadmission.services import chat as chat_service

router = APIRouter(tags=["chat"])


async def _owned_session(session_id: UUID, user_id: str) -> ChatSession:
    session = await chats.get_session(str(session_id), user_id)
    if session is None:
        raise HTTPException(404, "Không tìm thấy cuộc trò chuyện")
    return session


@router.get("/models")
async def models() -> list[ModelInfo]:
    """Model gọi bằng API key trong .env. Model trên máy chủ của người dùng: xem /model-servers."""
    return chat_service.list_models()


@router.post("/chat")
async def chat(data: ChatRequest, user: CurrentUser) -> StreamingResponse:
    """Mỗi dòng trả về là một sự kiện JSON, xem `services.chat.answer`."""
    if data.session_id:
        await _owned_session(data.session_id, user.id)
    provider = await chat_service.find_provider(user.id, data.model_id)
    if provider is None:
        raise HTTPException(503, "Mô hình này hiện không khả dụng, vui lòng chọn mô hình khác")
    limits.chat_by_user.take(user.id)
    events = chat_service.answer(
        user.id, data.session_id and str(data.session_id), data.text, provider)

    async def lines():
        async with aclosing(events):
            async for event in events:
                yield json.dumps(event, ensure_ascii=False) + "\n"

    # nginx mặc định gom cả câu trả lời rồi mới gửi
    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


@router.get("/sessions")
async def sessions(user: CurrentUser) -> list[SessionOut]:
    return await chats.list_sessions(user.id)


@router.get("/session/{session_id}/messages")
async def messages(session_id: UUID, user: CurrentUser) -> SessionMessages:
    session = await _owned_session(session_id, user.id)
    return SessionMessages(session=session, messages=await chats.list_messages(session.id))


@router.delete("/session/{session_id}")
async def delete(session_id: UUID, user: CurrentUser):
    if not await chats.delete_session(str(session_id), user.id):
        raise HTTPException(404, "Không tìm thấy cuộc trò chuyện")
    return reply(True, "Ok")
