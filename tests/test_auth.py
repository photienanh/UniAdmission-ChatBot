import asyncio
import time
from uuid import uuid4

import jwt
import pytest

from uniadmission.api import limits
from uniadmission.core import security
from uniadmission.core.config import settings


async def test_register_and_login(make_client):
    client = await make_client()
    form = {"full_name": "A", "username": "alice", "email": "a@example.com", "password": "password"}
    assert (await client.post("/api/auth/register", json=form)).json()["next"] == "/chat"
    assert (await client.post("/api/auth/check")).status_code == 200
    assert (await client.post("/api/auth/register", json=form)).status_code == 409
    login = {"username": "alice", "password": "sai"}
    assert (await client.post("/api/auth/login", json=login)).status_code == 401


async def test_logout_clears_cookie(make_client):
    client = await make_client("alice")
    response = await client.post("/api/auth/logout")
    assert response.status_code == 200
    assert [c.split("=")[0] for c in response.headers.get_list("set-cookie")] == ["jwt"]
    assert (await client.post("/api/auth/check")).status_code == 401


async def test_logout_works_with_invalid_token(make_client):
    client = await make_client()
    client.cookies.set("jwt", "expired-or-broken")
    response = await client.post("/api/auth/logout")
    assert response.status_code == 200 and "jwt=" in response.headers["set-cookie"]


@pytest.mark.parametrize("path", ["/", "/login", "/register"])
async def test_public_pages(make_client, path):
    response = await (await make_client()).get(path)
    assert response.status_code == 200 and "<html" in response.text


@pytest.mark.parametrize("path", ["/", "/chat", "/delete_account"])
async def test_user_pages(make_client, path):
    response = await (await make_client("alice")).get(path)
    assert response.status_code == 200 and "<html" in response.text


async def test_anonymous_is_redirected_to_login(make_client):
    response = await (await make_client()).get("/chat")
    assert response.status_code == 307 and response.headers["location"].startswith("/login")


def form(username, password="password"):
    return {"full_name": "A", "username": username, "email": f"{username}@example.com", "password": password}


async def status(client):
    return (await client.post("/api/auth/check")).status_code


async def with_token(make_client, token):
    client = await make_client()
    client.cookies.set("jwt", token)
    return client


async def test_logout_revokes_the_token(make_client):
    client = await make_client("alice")
    stolen = await with_token(make_client, client.cookies["jwt"])
    assert await status(stolen) == 200
    await client.post("/api/auth/logout")
    assert await status(stolen) == 401


async def test_old_token_does_not_open_a_new_account_with_the_same_name(make_client):
    client = await make_client("alice")
    old = await with_token(make_client, client.cookies["jwt"])
    deleted = await client.post("/api/auth/delete_account", json={"confirm": "DELETE", "password": "password"})
    assert deleted.status_code == 200
    assert (await (await make_client()).post("/api/auth/register", json=form("alice"))).status_code == 200
    assert await status(old) == 401


async def test_active_session_is_renewed(make_client, monkeypatch):
    now = time.time()
    client = await make_client("alice")
    assert "set-cookie" not in (await client.get("/sessions")).headers  # Token còn mới

    monkeypatch.setattr(security.time, "time", lambda: now - settings.jwt_duration * 0.6)
    await client.post("/api/auth/login", json={"username": "alice", "password": "password"})
    monkeypatch.undo()
    old = client.cookies["jwt"]
    assert "jwt=" in (await client.get("/model-servers")).headers["set-cookie"]  # Trang chat gọi định kỳ
    assert client.cookies["jwt"] != old and await status(client) == 200

    # Đăng xuất lúc token đang cần gia hạn: cookie bị xoá, không bị gắn token mới
    late = await with_token(make_client, old)
    cookies = (await late.post("/api/auth/logout")).headers.get_list("set-cookie")
    assert len(cookies) == 1 and "Max-Age=0" in cookies[0]


async def test_expired_or_old_style_token_is_rejected(make_client):
    for claims in ({"sub": "alice"}, {"sub": "alice", "ver": 0}, {"sub": str(uuid4()), "ver": 0}):
        token = jwt.encode({**claims, "exp": int(time.time()) + 60}, settings.jwt_secret_key, algorithm="HS256")
        assert await status(await with_token(make_client, token)) == 401


async def test_cookie_is_secure_on_https_only(make_client):
    client = await make_client("alice")
    login = {"username": "alice", "password": "password"}
    assert "Secure" not in (await client.post("/api/auth/login", json=login)).headers["set-cookie"]
    assert "Secure" in (await client.post("https://test/api/auth/login", json=login)).headers["set-cookie"]


async def test_short_password_is_rejected(make_client):
    client = await make_client()
    assert (await client.post("/api/auth/register", json=form("alice", "1234567"))).status_code == 422
    assert (await client.post("/api/auth/register", json=form("alice", "12345678"))).status_code == 200


async def test_wrong_passwords_are_limited(make_client):
    client = await make_client("alice")
    await make_client("bob")
    wrong, right = ({"username": "alice", "password": p} for p in ("sai", "password"))
    for _ in range(15):  # Đăng nhập đúng không bị tính
        assert (await client.post("/api/auth/login", json=right)).status_code == 200
    # Gửi dồn cùng lúc cũng chỉ được thử 10 lần
    codes = [r.status_code for r in await asyncio.gather(
        *(client.post("/api/auth/login", json=wrong) for _ in range(15)))]
    assert (codes.count(401), codes.count(429)) == (10, 5)
    blocked = await client.post("/api/auth/login", json=right)
    assert blocked.status_code == 429 and "phút" in blocked.json()["detail"] and int(blocked.headers["retry-after"]) > 0
    assert (await client.post("/api/auth/login", json={**right, "username": "bob"})).status_code == 200


async def test_registrations_are_limited(make_client, monkeypatch):
    monkeypatch.setattr(limits.register_by_ip, "limit", 2)
    client = await make_client()
    codes = [(await client.post("/api/auth/register", json=form(f"user{i}"))).status_code for i in range(3)]
    assert codes == [200, 200, 429]


async def test_accounts_ignore_letter_case(make_client):
    client = await make_client("alice")
    assert (await client.post("/api/auth/login", json={"username": "Alice", "password": "password"})).status_code == 200
    assert (await client.post("/api/auth/register", json={**form("ALICE"), "email": "x@example.com"})).status_code == 409
    assert (await client.post("/api/auth/register", json={**form("bob"), "email": "Alice@Example.com"})).status_code == 409
    # Đổi kiểu chữ không được thêm lượt thử mật khẩu
    names = ["alice", "ALICE", "Alice", "aLice"] * 3
    codes = [(await client.post("/api/auth/login", json={"username": n, "password": "sai"})).status_code for n in names]
    assert codes == [401] * 10 + [429] * 2


async def test_nul_is_rejected(make_client):
    client = await make_client("alice")
    for path, body in (("/api/auth/login", {"username": "a\0", "password": "x"}), ("/api/auth/register", form("a\0")),
                       ("/model-servers", {"url": "http://a\0.b"}), ("/chat", {"text": "a\0b", "model_id": "x"})):
        assert (await client.post(path, json=body)).status_code == 422, path


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_api_docs_are_hidden_in_production(make_client, path):
    assert (await (await make_client()).get(path)).status_code == 404
