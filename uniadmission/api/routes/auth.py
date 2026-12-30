"""Đăng nhập, đăng ký, đăng xuất và xoá tài khoản."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from uniadmission.api.deps import NO_CACHE, CurrentUser, reply
from uniadmission.api.schemas import DeleteAccountRequest, LoginRequest, RegisterRequest
from uniadmission.core.config import settings
from uniadmission.core.security import create_token, verify_password
from uniadmission.database.repositories import users

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _sign_in(response: JSONResponse, username: str) -> JSONResponse:
    response.set_cookie(
        "jwt", create_token(username), max_age=settings.jwt_duration, httponly=True, samesite="lax")
    return response


@router.post("/check")
async def check(user: CurrentUser):
    return reply(True, "Valid")


@router.post("/login")
async def login(data: LoginRequest):
    user = await users.get_user(data.username)
    if user is None or not await asyncio.to_thread(verify_password, user.password_hash, data.password):
        return reply(False, "Tên đăng nhập hoặc mật khẩu không đúng", status_code=401)
    return _sign_in(reply(True, "Đăng nhập thành công", "/chat"), user.username)


@router.post("/register")
async def register(data: RegisterRequest):
    if not await users.create_user(data.username, data.email, data.full_name, data.password):
        return reply(False, "Tên người dùng hoặc email đã tồn tại", status_code=409)
    return _sign_in(reply(True, "Đăng ký thành công", "/chat"), data.username)


@router.post("/logout")
async def logout():
    # Không yêu cầu token hợp lệ: token hết hạn vẫn phải xoá được cookie
    response = reply(True, "Đăng xuất thành công", "/login")
    response.delete_cookie("jwt")
    response.headers.update(NO_CACHE)
    return response


@router.post("/delete_account")
async def delete_account(data: DeleteAccountRequest, user: CurrentUser):
    if data.confirm != "DELETE":
        return reply(False, 'Vui lòng nhập "DELETE" để xác nhận', status_code=400)
    if not await asyncio.to_thread(verify_password, user.password_hash, data.password):
        return reply(False, "Mật khẩu không đúng", status_code=401)
    await users.delete_user(user.id)
    return reply(True, "Tài khoản đã được xoá thành công", "/login")
