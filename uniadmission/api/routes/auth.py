"""Đăng nhập, đăng ký, đăng xuất và xoá tài khoản."""

import asyncio

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from uniadmission.api import limits
from uniadmission.api.deps import COOKIE, NO_CACHE, CurrentUser, current_user, reply, set_token
from uniadmission.api.schemas import DeleteAccountRequest, LoginRequest, RegisterRequest
from uniadmission.core.security import create_token, verify_password
from uniadmission.database.models import User
from uniadmission.database.repositories import users

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _sign_in(request: Request, response: JSONResponse, user: User) -> JSONResponse:
    set_token(response, create_token(user.id, user.token_version), request.url.scheme)
    return response


def _ip(request: Request) -> str:
    # Sau nginx phải có X-Forwarded-For, không thì mọi người dùng chung một IP
    return request.client.host if request.client else ""


async def _password_is_right(request: Request, name: str, user: User | None, password: str) -> bool:
    """Chỉ lần sai mới bị tính vào giới hạn. Tính trước khi kiểm tra để gửi dồn cùng lúc cũng không lách được."""
    ip = _ip(request)
    account = (ip, user.id if user else name.lower())  # Đổi chữ hoa, chữ thường cũng vẫn là tài khoản đó
    limits.password_by_account.take(account)
    limits.password_by_ip.take(ip)
    if user is None or not await asyncio.to_thread(verify_password, user.password_hash, password):
        return False
    limits.password_by_account.give_back(account)
    limits.password_by_ip.give_back(ip)
    return True


@router.post("/check")
async def check(user: CurrentUser):
    return reply(True, "Valid")


@router.post("/login")
async def login(data: LoginRequest, request: Request):
    user = await users.get_user(data.username)
    if not await _password_is_right(request, data.username, user, data.password):
        return reply(False, "Tên đăng nhập hoặc mật khẩu không đúng", status_code=401)
    return _sign_in(request, reply(True, "Đăng nhập thành công", "/chat"), user)


@router.post("/register")
async def register(data: RegisterRequest, request: Request):
    limits.register_by_ip.take(_ip(request))
    user = await users.create_user(data.username, data.email, data.full_name, data.password)
    if user is None:
        return reply(False, "Tên người dùng hoặc email đã tồn tại", status_code=409)
    return _sign_in(request, reply(True, "Đăng ký thành công", "/chat"), user)


@router.post("/logout")
async def logout(request: Request):
    # Không yêu cầu token hợp lệ: token hết hạn vẫn phải xoá được cookie
    try:
        await users.revoke_tokens((await current_user(request)).id)
    except HTTPException:
        pass
    response = reply(True, "Đăng xuất thành công", "/login")
    response.delete_cookie(COOKIE)
    response.headers.update(NO_CACHE)
    return response


@router.post("/delete_account")
async def delete_account(data: DeleteAccountRequest, request: Request, user: CurrentUser):
    if data.confirm != "DELETE":
        return reply(False, 'Vui lòng nhập "DELETE" để xác nhận', status_code=400)
    if not await _password_is_right(request, user.username, user, data.password):
        return reply(False, "Mật khẩu không đúng", status_code=401)
    await users.delete_user(user.id)
    response = reply(True, "Tài khoản đã được xoá thành công", "/login")
    response.delete_cookie(COOKIE)
    return response
