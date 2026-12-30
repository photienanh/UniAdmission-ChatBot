"""Phụ thuộc và tiện ích dùng chung của các route."""

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from uniadmission.core.config import settings
from uniadmission.core.security import create_token, read_token
from uniadmission.database.models import User
from uniadmission.database.repositories import users

NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate, max-age=0"}
COOKIE = "jwt"


def reply(success: bool, detail: str, next: Any = None, status_code: int = 200) -> JSONResponse:
    """Dạng phản hồi mà giao diện đang dùng."""
    content = {"success": success, "detail": detail}
    if next is not None:
        content["next"] = next
    return JSONResponse(content, status_code=status_code)


def set_token(response: Response, token: str, scheme: str) -> None:
    # Chạy trên máy hay mạng LAN thì chỉ có HTTP, bật Secure sẽ không đăng nhập được.
    # Sau nginx phải có `proxy_set_header X-Forwarded-Proto $scheme`, không thì ở đây luôn thấy HTTP
    response.set_cookie(
        COOKIE, token, max_age=settings.jwt_duration, httponly=True, samesite="lax", secure=scheme == "https")


async def current_user(request: Request) -> User:
    cookie = request.cookies.get(COOKIE)
    token = read_token(cookie) if cookie else None
    user = await users.get_user_by_id(token.user_id) if token else None
    if user is None or user.token_version != token.version:
        raise HTTPException(401, "Chưa đăng nhập hoặc phiên đã hết hạn")
    if token.should_renew:
        request.state.new_token = create_token(user.id, user.token_version)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


class RenewToken:
    """Gắn token mới mà `current_user` vừa tạo vào phản hồi, dù route trả về kiểu gì."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})

        async def send_with_token(message):
            if message["type"] == "http.response.start" and (token := state.get("new_token")):
                headers = list(message.get("headers", []))
                # Route tự đặt hoặc xoá cookie (đăng nhập, đăng xuất) thì giữ nguyên ý của nó
                if not any(name.lower() == b"set-cookie" for name, _ in headers):
                    carrier = Response()
                    set_token(carrier, token, scope["scheme"])
                    headers += [h for h in carrier.raw_headers if h[0] == b"set-cookie"]
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_token)
