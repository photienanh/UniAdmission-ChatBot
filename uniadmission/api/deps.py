"""Phụ thuộc và tiện ích dùng chung của các route."""

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from uniadmission.core.security import read_username
from uniadmission.database.models import User
from uniadmission.database.repositories import users

NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate, max-age=0"}


def reply(success: bool, detail: str, next: Any = None, status_code: int = 200) -> JSONResponse:
    """Dạng phản hồi mà giao diện đang dùng."""
    content = {"success": success, "detail": detail}
    if next is not None:
        content["next"] = next
    return JSONResponse(content, status_code=status_code)


async def current_user(request: Request) -> User:
    token = request.cookies.get("jwt")
    username = read_username(token) if token else None
    user = await users.get_user(username) if username else None
    if user is None:
        raise HTTPException(401, "Chưa đăng nhập hoặc phiên đã hết hạn")
    return user


CurrentUser = Annotated[User, Depends(current_user)]
