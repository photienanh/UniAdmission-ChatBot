import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from uniadmission.api import limits
from uniadmission.database.repositories import chats, users
from uniadmission.llm import providers

MODEL = "openai:gpt-6-luna"


def payload(text="hi", session_id=None, model_id=MODEL):
    return {"text": text, "model_id": model_id, "session_id": session_id}


async def ask(client, **kwargs):
    """Trả về (dữ liệu gộp từ các sự kiện, câu trả lời người dùng nhìn thấy)."""
    response = await client.post("/chat", json=payload(**kwargs))
    assert response.status_code == 200, response.text
    events = [json.loads(line) for line in response.text.splitlines()]
    data, answer = {"events": events}, ""
    for event in events:
        data.update(event)
        if event["type"] == "text":
            answer += event["text"]
        elif event["type"] == "discard":
            answer = ""
        elif event["type"] == "error":
            answer += event["message"]
    return data, answer


async def test_conversation_is_saved_and_remembered(make_client, llm):
    client = await make_client("alice")
    data, answer = await ask(client, text="Điểm chuẩn UET?")
    assert answer == "xin chào"

    [listed] = (await client.get("/sessions")).json()
    assert listed["id"] == data["session_id"] and listed["title"] == "Điểm chuẩn UET?"
    messages = (await client.get(f"/session/{data['session_id']}/messages")).json()["messages"]
    assert [(m["role"], m["text"], m["model_id"]) for m in messages] == [
        ("user", "Điểm chuẩn UET?", MODEL), ("bot", "xin chào", MODEL)]

    await ask(client, text="Còn học phí?", session_id=data["session_id"])
    assert [m.type for m in llm.received[-1]] == ["system", "human", "ai", "human"]
    assert llm.received[-1][-1].content == "Còn học phí?"


async def test_history_is_limited(make_client, llm):
    client = await make_client("alice")
    data, _ = await ask(client, text="câu 0")
    for i in range(1, 9):
        await ask(client, text=f"câu {i}", session_id=data["session_id"])
    # 8 câu cũ còn vừa, tới câu thứ 9 thì bỏ một nửa
    assert len(llm.received[-1]) == 1 + 16 + 1
    await ask(client, text="câu 9", session_id=data["session_id"])
    assert len(llm.received[-1]) == 1 + 8 + 1
    assert llm.received[-1][1].content.endswith("câu 5") and "“câu 0”; “câu 1”" in llm.received[-1][1].content


async def test_cannot_use_session_of_other_user(make_client, llm):
    alice, bob = await make_client("alice"), await make_client("bob")
    data, _ = await ask(alice, text="bí mật")
    session_id = data["session_id"]
    assert (await bob.post("/chat", json=payload(session_id=session_id))).status_code == 404
    assert (await bob.get(f"/session/{session_id}/messages")).status_code == 404
    assert (await bob.delete(f"/session/{session_id}")).status_code == 404
    assert len(llm.received) == 1
    assert (await alice.delete(f"/session/{session_id}")).status_code == 200
    assert (await alice.get("/sessions")).json() == []


async def test_each_session_has_its_own_page(make_client, llm):
    alice, bob, guest = await make_client("alice"), await make_client("bob"), await make_client()
    path = f"/chat/{(await ask(alice, text='câu hỏi'))[0]['session_id']}"
    page = await alice.get(path)
    assert page.status_code == 200 and "<html" in page.text
    assert (await guest.get(path)).headers["location"] == f"/login?next={path}"
    # Của người khác, không tồn tại hay viết sai đều về đoạn chat mới
    for client, wrong in [(bob, path), (alice, f"/chat/{uuid4()}"), (alice, "/chat/abc")]:
        response = await client.get(wrong)
        assert response.status_code == 307 and response.headers["location"] == "/chat"


async def test_model_error_is_reported_and_not_saved(make_client, llm):
    llm.failing = {"openai", "deepseek"}
    client = await make_client("alice")
    data, answer = await ask(client)
    assert "không gọi được mô hình" in answer and "secret detail" not in answer
    assert await chats.list_messages(data["session_id"]) == []
    assert (await client.get("/sessions")).json() == []


async def test_fallback_provider_is_used_and_recorded(make_client, llm):
    llm.failing = {"openai"}
    data, answer = await ask(await make_client("alice"))
    assert answer == "xin chào"
    assert (await chats.list_messages(data["session_id"]))[1].model_id == "deepseek:deepseek-flash"


async def test_anonymous_cannot_chat(make_client, llm):
    assert (await (await make_client()).post("/chat", json=payload())).status_code == 401
    assert llm.received == []


async def test_unknown_model_is_rejected(make_client, llm):
    client = await make_client("alice")
    for model_id in ("nope", "openrouter:deepseek/deepseek-v4.1-flash-1214"):  # OpenRouter chưa có key
        assert (await client.post("/chat", json=payload(model_id=model_id))).status_code == 503


async def test_models_are_listed_with_default_first(make_client):
    models = (await (await make_client()).get("/models")).json()
    assert [m["id"] for m in models] == [MODEL, "deepseek:deepseek-flash"]


async def test_concurrent_conversations_are_all_saved(make_client, llm, monkeypatch):
    monkeypatch.setattr(limits.chat_by_user, "limit", 20)
    client = await make_client("alice")
    results = await asyncio.wait_for(asyncio.gather(*(ask(client, text=f"câu {i}") for i in range(20))), 20)
    assert all(answer == "xin chào" for _, answer in results)
    assert len((await client.get("/sessions")).json()) == 20


async def test_deleting_account_removes_conversations(make_client, llm):
    client = await make_client("alice")
    data, _ = await ask(client)
    wrong = await client.post("/api/auth/delete_account", json={"confirm": "DELETE", "password": "x"})
    assert wrong.status_code == 401
    done = await client.post("/api/auth/delete_account", json={"confirm": "DELETE", "password": "password"})
    assert done.status_code == 200
    assert await users.get_user("alice") is None
    assert await chats.list_messages(data["session_id"]) == []


# --- Request thật gửi tới từng provider (chặn ở tầng HTTP) ---

@pytest.mark.parametrize("provider_id, path, expected, absent", [
    ("openai", "/v1/responses",
     {"model": "gpt-6-luna", "max_output_tokens": 100, "reasoning": {"effort": "none"}}, {"temperature", "top_p"}),
    ("deepseek", "/chat/completions",
     {"model": "deepseek-flash", "max_tokens": 100, "temperature": 0.3, "thinking": {"type": "disabled"}},
     {"max_completion_tokens"}),
    ("openrouter", "/api/v1/chat/completions",
     {"model": "deepseek/deepseek-v4.1-flash-1214", "max_tokens": 100, "reasoning": {"enabled": False}},
     {"max_completion_tokens"}),
])
async def test_provider_request(monkeypatch, provider_id, path, expected, absent):
    from uniadmission.core.config import settings
    from uniadmission.core.types import GenerationParams

    monkeypatch.setattr(settings, "openrouter_api_key", "test")
    seen = {}

    def handler(request):
        seen.update(path=request.url.path, body=json.loads(request.content))
        return httpx.Response(400, json={"error": {"message": "stop"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = providers.PROVIDERS[provider_id].build(
            GenerationParams(temperature=0.3, max_tokens=100), http_async_client=client)
        with pytest.raises(Exception, match="stop"):
            async for _ in model.astream([("system", "s"), ("human", "h")]):
                pass
    assert seen["path"] == path
    assert expected.items() <= seen["body"].items() and seen["body"]["stream"] is True
    assert not absent & seen["body"].keys()


async def test_questions_are_limited_per_user(make_client, llm, monkeypatch):
    alice, bob = await make_client("alice"), await make_client("bob")
    for _ in range(10):
        await ask(alice)
    blocked = await alice.post("/chat", json=payload())
    assert blocked.status_code == 429 and "10 câu" in blocked.json()["detail"]
    await ask(bob)
    monkeypatch.setattr(limits.chat_by_user, "seconds", 0)  # Như thể đã qua một phút
    await ask(alice)


async def test_nul_from_the_model_does_not_lose_the_answer(make_client, llm):
    client = await make_client("alice")
    llm.turns = ["xin\0 chào"]
    data, _ = await ask(client)
    messages = (await client.get(f"/session/{data['session_id']}/messages")).json()["messages"]
    assert data["type"] == "done" and messages[1]["text"] == "xin chào"
