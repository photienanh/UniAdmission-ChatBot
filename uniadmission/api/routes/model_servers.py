"""Máy chủ mô hình của người dùng: kết nối, xem trạng thái, gỡ."""

from uuid import UUID

from fastapi import APIRouter, HTTPException

from uniadmission.api.deps import CurrentUser, reply
from uniadmission.api.schemas import ModelServerOut, ModelServerRequest
from uniadmission.services import model_servers

router = APIRouter(prefix="/model-servers", tags=["model servers"])


@router.get("")
async def list_servers(user: CurrentUser) -> list[ModelServerOut]:
    """Ping các máy chủ rồi trả về trạng thái; giao diện gọi định kỳ."""
    return await model_servers.list_servers(user.id)


@router.post("", status_code=201)
async def connect(data: ModelServerRequest, user: CurrentUser) -> ModelServerOut:
    try:
        return await model_servers.connect(user.id, data.url, data.api_key)
    except model_servers.ServerError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/{server_id}")
async def disconnect(server_id: UUID, user: CurrentUser):
    if not await model_servers.disconnect(user.id, str(server_id)):
        raise HTTPException(404, "Không tìm thấy máy chủ")
    return reply(True, "Ok")
