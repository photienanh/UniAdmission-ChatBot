"""Tài khoản."""

import asyncio

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError

from uniadmission.core.security import hash_password
from uniadmission.database.connection import session
from uniadmission.database.models import User


async def get_user(username: str) -> User | None:
    """Không phân biệt chữ hoa, chữ thường."""
    async with session() as db:
        return await db.scalar(select(User).where(func.lower(User.username) == func.lower(username)))


async def get_user_by_id(user_id: str) -> User | None:
    async with session() as db:
        return await db.get(User, user_id)


async def create_user(username: str, email: str, full_name: str, password: str) -> User | None:
    """Trả về None nếu username hoặc email đã tồn tại, không phân biệt chữ hoa, chữ thường."""
    password_hash = await asyncio.to_thread(hash_password, password)
    try:
        async with session() as db:
            user = User(
                username=username, email=email, full_name=full_name,
                password_hash=password_hash,
            )
            db.add(user)
        return user
    except IntegrityError:
        return None


async def revoke_tokens(user_id: str) -> None:
    """Mọi token đã phát cho người này, trên mọi thiết bị, đều không dùng được nữa."""
    async with session() as db:
        await db.execute(update(User).where(User.id == user_id).values(token_version=User.token_version + 1))


async def delete_user(user_id: str) -> None:
    """Xoá tài khoản cùng toàn bộ hội thoại (ON DELETE CASCADE)."""
    async with session() as db:
        await db.execute(delete(User).where(User.id == user_id))
