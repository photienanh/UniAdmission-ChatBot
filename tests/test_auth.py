import pytest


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
