"""Tài khoản."""

import asyncio

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from uniadmission.core.security import hash_password
from uniadmission.database.connection import session
from uniadmission.database.models import User


async def get_user(username: str) -> User | None:
    async with session() as db:
        return await db.scalar(select(User).where(User.username == username))


async def create_user(username: str, email: str, full_name: str, password: str) -> bool:
    """Trả về False nếu username hoặc email đã tồn tại."""
    password_hash = await asyncio.to_thread(hash_password, password)
    try:
        async with session() as db:
            db.add(User(
                username=username, email=email, full_name=full_name,
                password_hash=password_hash,
            ))
        return True
    except IntegrityError:
        return False


async def delete_user(user_id: str) -> None:
    """Xoá tài khoản cùng toàn bộ hội thoại (ON DELETE CASCADE)."""
    async with session() as db:
        await db.execute(delete(User).where(User.id == user_id))
