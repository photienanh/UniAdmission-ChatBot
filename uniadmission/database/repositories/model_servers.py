"""Máy chủ mô hình của từng người dùng."""

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from uniadmission.database.connection import session
from uniadmission.database.models import ModelServer


async def list_servers(user_id: str) -> list[ModelServer]:
    async with session() as db:
        return list(await db.scalars(
            select(ModelServer).where(ModelServer.user_id == user_id).order_by(ModelServer.created_at)))


async def get_server(server_id: str, user_id: str) -> ModelServer | None:
    async with session() as db:
        return await db.scalar(
            select(ModelServer).where(ModelServer.id == server_id, ModelServer.user_id == user_id))


async def count_others(user_id: str, url: str) -> int:
    async with session() as db:
        return await db.scalar(select(func.count()).select_from(ModelServer).where(
            ModelServer.user_id == user_id, ModelServer.url != url))


async def save_server(user_id: str, url: str, api_key: str, models: list[dict]) -> ModelServer:
    """Kết nối lại cùng địa chỉ thì cập nhật key và danh sách model."""
    changed = {"api_key": api_key, "models": models}
    async with session() as db:
        return await db.scalar(
            insert(ModelServer).values(user_id=user_id, url=url, **changed)
            .on_conflict_do_update(index_elements=["user_id", "url"], set_=changed)
            .returning(ModelServer))


async def update_models(server_id: str, models: list[dict]) -> None:
    async with session() as db:
        await db.execute(update(ModelServer).where(ModelServer.id == server_id).values(models=models))


async def delete_server(server_id: str, user_id: str) -> bool:
    async with session() as db:
        result = await db.execute(
            delete(ModelServer).where(ModelServer.id == server_id, ModelServer.user_id == user_id))
        return result.rowcount > 0
