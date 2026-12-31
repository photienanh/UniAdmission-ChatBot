"""Kết nối máy chủ mô hình của người dùng và chat qua đó."""

import asyncio
import json

import httpx
import pytest

from tests.test_chat import MODEL, ask, payload
from uniadmission.agents import base, orchestrator, prompts, web_researcher
from uniadmission.agents.history import CUT
from uniadmission.core.config import settings
from uniadmission.database.repositories import chats
from uniadmission.services import model_servers

URL = "https://worker.example.app/v1"
QWEN = "Qwen3-4B"


class FakeServer:
    """Máy chủ kiểu OpenAI chạy ở tầng HTTP; `turns` là các đoạn stream của từng lượt."""

    def __init__(self):
        self.models = [{"id": QWEN, "object": "model", "owned_by": "vllm", "max_model_len": 16_384}]
        self.key, self.online, self.turns, self.error = "", True, [], None
        self.pings, self.requests = 0, []
        self.usage = None  # Số token của prompt mà máy chủ báo về
        self.follow_ups, self.follow_up_requests = [], []  # Bước làm rõ câu hỏi nối tiếp; hết kịch bản thì bị bỏ qua

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if not self.online:
            raise httpx.ConnectError("chết")
        if self.key and request.headers.get("authorization") != f"Bearer {self.key}":
            return httpx.Response(401)
        if request.url.path == "/v1/models":
            self.pings += 1
            await asyncio.sleep(0.01)
            return httpx.Response(200, json={"object": "list", "data": self.models})
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        follow_up = body["messages"][0]["content"] == prompts.FOLLOW_UP
        (self.follow_up_requests if follow_up else self.requests).append(body)
        if self.error:
            return self.error
        turns = (self.follow_ups or ["?"]) if follow_up else self.turns
        turn = turns.pop(0)
        while not follow_up and self.requests[-1].get("tool_choice") == "none" and not isinstance(turn, str):
            turn = self.turns.pop(0)
        deltas = [{"content": c} for c in turn] if isinstance(turn, str) else [
            {"tool_calls": [{"index": i, "id": f"c{i}", "type": "function",
                             "function": {"name": name, "arguments": json.dumps(args)}}]}
            for i, (name, args) in enumerate(turn)]
        lines = [json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 0, "model": QWEN,
                             "choices": [{"index": 0, "delta": d, "finish_reason": None}]}) for d in deltas]
        if self.usage:
            lines.append(json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 0, "model": QWEN, "choices": [],
                                     "usage": {"prompt_tokens": self.usage, "completion_tokens": 50, "total_tokens": self.usage + 50}}))
        body = "".join(f"data: {line}\n\n" for line in [*lines, "[DONE]"])
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


@pytest.fixture
def server(monkeypatch):
    fake = FakeServer()
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    monkeypatch.setattr(model_servers, "_http", lambda: client)
    return fake


def expire_pings():
    model_servers._statuses.clear()


async def connect(client, url=URL, api_key="", status=201):
    response = await client.post("/model-servers", json={"url": url, "api_key": api_key})
    assert response.status_code == status, response.text
    return response.json()


@pytest.mark.parametrize("raw", [
    "https://worker.example.app", "worker.example.app/", " https://worker.example.app/v1/ ",
    "https://worker.example.app/v1/models", "https://worker.example.app/v1/chat/completions"])
def test_url_is_normalized(raw):
    assert model_servers.normalize_url(raw) == URL


def test_url_keeps_port_and_custom_path():
    assert model_servers.normalize_url("http://localhost:11434") == "http://localhost:11434/v1"
    assert model_servers.normalize_url("https://a.b/openai/v2/") == "https://a.b/openai/v2"
    assert model_servers.normalize_url("http://[::1]:8000") == "http://[::1]:8000/v1"


@pytest.mark.parametrize("raw", [
    "ftp://a.b", "file:///etc/passwd", "https://", "https://user:pass@a.b", "http://a.b:99999", "http://[::1", "   "])
def test_bad_url_is_rejected(raw):
    with pytest.raises(model_servers.ServerError):
        model_servers.normalize_url(raw)


async def test_connect_and_follow_status(make_client, server):
    client = await make_client("alice")
    added = await connect(client, "worker.example.app")
    assert (added["url"], added["name"], added["online"]) == (URL, "worker.example.app", True)
    assert [m["name"] for m in added["models"]] == [QWEN]

    server.online = False
    assert (await client.get("/model-servers")).json()[0]["online"] is True  # Còn trong hạn của lần ping trước
    expire_pings()
    [offline] = (await client.get("/model-servers")).json()
    assert offline["online"] is False and "Không kết nối được" in offline["error"]
    assert offline["models"] == added["models"]  # Vẫn hiện tên model khi máy chủ tắt

    server.online, server.models = True, [{"id": "Model mới"}]
    expire_pings()
    [online] = (await client.get("/model-servers")).json()
    assert online["online"] is True and [m["name"] for m in online["models"]] == ["Model mới"]

    assert (await client.delete(f"/model-servers/{added['id']}")).status_code == 200
    assert (await client.get("/model-servers")).json() == []


@pytest.mark.parametrize("extra, context", [
    ({"max_model_len": 32_768}, 32_768), ({"meta": {"n_ctx": 12_000}}, 12_000), ({"meta": None}, 16_384), ({}, 16_384)])
def test_context_is_read_from_the_model_list(extra, context):
    assert model_servers._read_models({"data": [{"id": "a", **extra}]}) == [{"name": "a", "context": context}]


async def test_simultaneous_checks_share_one_ping(make_client, server):
    client = await make_client("alice")
    await connect(client)
    expire_pings()
    server.pings = 0
    await asyncio.gather(*(client.get("/model-servers") for _ in range(10)))
    assert server.pings == 1


async def test_api_key(make_client, server):
    server.key = "s3cret"
    client = await make_client("alice")
    assert "yêu cầu API key" in (await connect(client, status=400))["detail"]
    assert "không đúng" in (await connect(client, api_key="sai", status=400))["detail"]
    first = await connect(client, api_key="s3cret")
    server.key = "key-moi"  # Notebook chạy lại sinh key khác: kết nối lại cùng địa chỉ là đủ
    assert (await connect(client, api_key="key-moi"))["id"] == first["id"]
    listed = (await client.get("/model-servers")).text
    assert "key-moi" not in listed and len(json.loads(listed)) == 1


@pytest.mark.parametrize("respond, message", [
    (lambda r: httpx.Response(200, text="<html>"), "không phải API kiểu OpenAI"),
    (lambda r: httpx.Response(200, json=[]), "không phải API kiểu OpenAI"),
    (lambda r: httpx.Response(200, json={"data": [{"id": 5}]}), "không phải API kiểu OpenAI"),
    (lambda r: httpx.Response(200, json={"data": []}), "chưa có model"),
    (lambda r: httpx.Response(200, json={"data": [{"id": "a", "max_model_len": 4096}]}), "quá ngắn"),
    (lambda r: httpx.Response(200, content=b"x" * 1_100_000), "quá lớn"),
    (lambda r: httpx.Response(500, text="secret detail"), "HTTP 500"),
    (lambda r: httpx.Response(302, headers={"location": "http://169.254.169.254/"}), "HTTP 302"),
    (lambda r: httpx.Response(404, headers={"ngrok-error-code": "ERR_NGROK_3200"}), "ngrok không hoạt động"),
])
async def test_server_must_follow_the_standard(make_client, monkeypatch, respond, message):
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(model_servers, "_http", lambda: client)
    detail = (await connect(await make_client("alice"), status=400))["detail"]
    assert message in detail and "secret" not in detail


async def test_servers_are_private(make_client, server, llm):
    alice, bob = await make_client("alice"), await make_client("bob")
    added = await connect(alice)
    assert (await bob.get("/model-servers")).json() == []
    assert (await bob.delete(f"/model-servers/{added['id']}")).status_code == 404
    model_id = added["models"][0]["id"]
    assert (await bob.post("/chat", json=payload(model_id=model_id))).status_code == 503
    assert (await (await make_client()).get("/model-servers")).status_code == 401


async def test_number_of_servers_is_limited(make_client, server, monkeypatch):
    monkeypatch.setattr(model_servers, "MAX_SERVERS", 1)
    client = await make_client("alice")
    await connect(client)
    await connect(client)  # Kết nối lại máy chủ cũ thì không tính thêm
    assert "chỉ kết nối được 1" in (await connect(client, "https://khac.example", status=400))["detail"]


# --- Chặn địa chỉ nội bộ: dùng transport thật ---

@pytest.fixture
async def real_http():
    yield
    await model_servers.close()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "[::1]", "[::ffff:127.0.0.1]", "10.0.0.5", "0.0.0.0",
                                  "169.254.169.254", "2130706433"])
async def test_internal_addresses_are_blocked(make_client, real_http, host):
    detail = (await connect(await make_client("alice"), f"http://{host}:5433", status=400))["detail"]
    assert "địa chỉ nội bộ" in detail


async def test_local_servers_can_be_allowed(make_client, real_http, monkeypatch):
    monkeypatch.setattr(settings, "allow_private_model_servers", True)
    seen = []

    async def handle(reader, writer):
        seen.append((await reader.readuntil(b"\r\n\r\n")).decode().lower())
        body = json.dumps({"data": [{"id": QWEN}]}).encode()
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (len(body), body))
        await writer.drain()
        writer.close()

    # Chỉ mở IPv4 trong khi localhost có thể ra ::1 trước, giống Ollama
    async with await asyncio.start_server(handle, "127.0.0.1", 0) as listener:
        port = listener.sockets[0].getsockname()[1]
        client = await make_client("alice")
        assert (await connect(client, f"http://localhost:{port}"))["online"]
        assert f"host: localhost:{port}" in seen[0]
        # Địa chỉ metadata của máy ảo thì không bao giờ được phép
        assert "nội bộ" in (await connect(client, "http://169.254.169.254", status=400))["detail"]


# --- Chat ---

async def test_same_agent_runs_on_the_server(make_client, server, knowledge):
    server.key = "s3cret"
    server.turns = [[("lookup_universities", {"schools": ["UET"], "sections": ["diem_chuan"]})], "AI lấy 26.26 điểm"]
    client = await make_client("alice")
    model_id = (await connect(client, api_key="s3cret"))["models"][0]["id"]
    data, answer = await ask(client, text="Điểm UET?", model_id=model_id)
    assert answer == "AI lấy 26.26 điểm" and data["model_id"] == model_id
    assert len(data["sources"]) == 2 and "discard" not in [e["type"] for e in data["events"]]
    assert (await chats.list_messages(data["session_id"]))[1].model_id == model_id

    first, second = server.requests
    assert first["model"] == QWEN and first["stream"] is True and first["tool_choice"] == "auto"
    assert "lookup_universities" in [t["function"]["name"] for t in first["tools"]]
    assert first["max_tokens"] == 4096 and first["stream_options"] == {"include_usage": True}
    assert first["chat_template_kwargs"] == {"enable_thinking": False}
    assert "Hỏi lại người dùng:" in first["messages"][0]["content"]
    assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "tool"]
    assert "Trí tuệ nhân tạo 26.26" in second["messages"][-1]["content"]


async def test_offline_server_cannot_chat(make_client, server, llm):
    client = await make_client("alice")
    model_id = (await connect(client))["models"][0]["id"]
    server.online = False
    expire_pings()
    assert (await client.post("/chat", json=payload(model_id=model_id))).status_code == 503
    assert llm.received == []


@pytest.mark.parametrize("status, detail, message", [
    (400, '"auto" tool choice requires --enable-auto-tool-choice', "chưa bật gọi công cụ"),
    (400, "maximum context length is 16384 tokens", "quá giới hạn"),
    (500, "secret detail", "HTTP 500"),
])
async def test_server_error_is_explained_and_never_falls_back(make_client, server, status, detail, message):
    client = await make_client("alice")
    model_id = (await connect(client))["models"][0]["id"]
    server.error = httpx.Response(status, json={"error": {"message": detail}})
    data, answer = await ask(client, model_id=model_id)
    assert message in answer and "secret" not in answer
    assert data["type"] == "error" and await chats.list_messages(data["session_id"]) == []


async def test_conversation_fits_the_context(make_client, server, knowledge, monkeypatch):
    server.models[0]["max_model_len"] = 8192
    client = await make_client("alice")
    model_id = (await connect(client))["models"][0]["id"]

    async def long_result(self, ctx):
        return "9" * 60_000

    monkeypatch.setattr(orchestrator.UNIVERSITY_TOOLS[0], "run", long_result)
    call = ("lookup_universities", {"schools": ["UET"], "sections": ["diem_chuan"]})
    session_id = None
    for i in range(4):
        server.turns = [[call, call], [call], [call], "a" * 3000]
        data, _ = await ask(client, text=f"câu {i}", model_id=model_id, session_id=session_id)
        session_id = data["session_id"]

    last = server.requests[-1]
    size = sum(len(m["content"] or "") for m in last["messages"]) + len(json.dumps(last["tools"], ensure_ascii=False))
    assert size <= (8192 - last["max_tokens"]) * base.CHARS_PER_TOKEN and last["max_tokens"] >= 1024
    assert [m["content"].endswith(CUT) for m in last["messages"] if m["role"] == "tool"][:2] == [True, True]
    assert last["tool_choice"] == "none"  # 8K token hết chỗ trước khi hết lượt
    assert any("câu 3" in m["content"] for m in last["messages"]) and "câu 0" not in [m["content"] for m in last["messages"]]
    # Phần đã gửi không đổi giữa các lượt, nếu không máy chủ phải đọc lại từ đầu
    before = server.requests[-2]["messages"]
    assert last["messages"][:len(before)] == before


async def test_real_token_count_decides_the_room(make_client, server, knowledge, monkeypatch):
    async def long_result(self, ctx):
        return "9" * 60_000

    monkeypatch.setattr(orchestrator.UNIVERSITY_TOOLS[0], "run", long_result)
    client = await make_client("alice")
    model_id = (await connect(client))["models"][0]["id"]
    sizes = {}
    for server.usage in (3_000, 9_000, 14_500):
        server.turns = [[("lookup_universities", {"schools": ["UET"], "sections": ["diem_chuan"]})], "xong"]
        await ask(client, model_id=model_id)
        request = server.requests[-1]
        sizes[server.usage] = len(request["messages"][-1]["content"])
        used = server.usage + 50 + sizes[server.usage] / base.CHARS_PER_TOKEN
        assert used + request["max_tokens"] <= 16_384 or request["max_tokens"] == base.MIN_ANSWER
    assert sizes[3_000] > sizes[9_000] > sizes[14_500]
    assert request["tool_choice"] == "none"  # Hết chỗ thì trả lời luôn, không tra thêm


async def test_web_search_is_lighter_on_the_server(make_client, server, fake_web):
    client = await make_client("alice")
    model_id = (await connect(client))["models"][0]["id"]
    server.turns = [[("research_web", {"task": "a"}), ("research_web", {"task": "b"})],
                    "x\ny\nz", "báo cáo", "xong"]
    _, answer = await ask(client, model_id=model_id)
    assert [q for q in fake_web if not q.startswith("http")] == ["x", "y"][:web_researcher.SERVER_QUERIES]
    assert answer == "xong" and "hết số nhiệm vụ" in server.requests[-1]["messages"][-1]["content"]


async def test_api_models_are_not_cut(make_client, llm, knowledge, monkeypatch):
    async def long_result(self, ctx):
        return "9" * 30_000

    monkeypatch.setattr(orchestrator.UNIVERSITY_TOOLS[0], "run", long_result)
    llm.turns = [[("lookup_universities", {"schools": ["UET"], "sections": ["diem_chuan"]})], "xong"]
    await ask(await make_client("alice"), model_id=MODEL)
    assert len(llm.received[1][-1].content) == 30_000


async def test_server_limit_holds_for_simultaneous_connects(make_client, server):
    client = await make_client("alice")
    responses = await asyncio.gather(*(
        client.post("/model-servers", json={"url": f"https://h{i}.example/v1"}) for i in range(15)))
    codes = [r.status_code for r in responses]
    assert (codes.count(201), codes.count(400)) == (model_servers.MAX_SERVERS, 5)
    saved = (await client.get("/model-servers")).json()
    assert len(saved) == model_servers.MAX_SERVERS
    await connect(client, saved[0]["url"])  # Kết nối lại máy chủ đã có thì vẫn được


async def test_endless_answer_is_cut(make_client, server, monkeypatch):
    monkeypatch.setattr(base, "MAX_REPLY_CHARS", 10)
    client = await make_client("alice")
    model = (await connect(client))["models"][0]["id"]
    server.turns = ["y" * 50]
    data, answer = await ask(client, model_id=model)
    assert answer == "y" * 10 and data["ended"] == "length"
    [saved] = (await client.get(f"/session/{data['session_id']}/messages")).json()["messages"][1:]
    assert saved["text"] == answer
    # Lời gọi tool dài vô tận cũng bị dừng, không được chạy
    server.turns = [[("search_universities", {"query": "z" * 50})]]
    data, answer = await ask(client, model_id=model)
    assert answer == "" and not [e for e in data["events"] if e["type"] == "step"]


async def test_huge_or_compressed_responses_are_refused(real_http, monkeypatch):
    monkeypatch.setattr(settings, "allow_private_model_servers", True)
    monkeypatch.setattr(model_servers, "MAX_RESPONSE_BYTES", 10_000)
    replies = {"/zip/models": (b"Content-Encoding: zstd\r\n", b"x"), "/big/models": (b"", b"x" * 50_000),
               "/ok/models": (b"", json.dumps({"data": [{"id": QWEN}]}).encode())}
    seen = []

    async def handle(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        seen.append(head.lower())
        extra, body = replies[head.split(" ")[1]]
        try:
            writer.write(b"HTTP/1.1 200 OK\r\n%sContent-Length: %d\r\nConnection: close\r\n\r\n%s" % (extra, len(body), body))
            await writer.drain()
            writer.close()
        except ConnectionError:
            pass

    async with await asyncio.start_server(handle, "127.0.0.1", 0) as listener:
        url = f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
        assert (await model_servers.fetch_models(f"{url}/ok", ""))[0]["name"] == QWEN
        for path in ("zip", "big"):
            with pytest.raises(model_servers.ServerError):
                await model_servers.fetch_models(f"{url}/{path}", "")
    assert "accept-encoding: identity" in seen[0]


@pytest.mark.parametrize("context, runs", [(12_000, True), (8192, False)])
async def test_follow_up_step_on_a_server(make_client, server, knowledge, context, runs):
    server.models[0]["max_model_len"] = context
    client = await make_client("alice")
    model_id = (await connect(client))["models"][0]["id"]
    server.turns = ["a" * 9_000, "a" * 9_000, "xong"]
    data, _ = await ask(client, text="viện trưởng viện AI uet", model_id=model_id)
    await ask(client, text="b" * 501, model_id=model_id, session_id=data["session_id"])
    server.follow_ups = ["CÂU: Danh sách giảng viên viện AI UET\nTRA: CÓ"]
    await ask(client, text="danh sách giảng viên", model_id=model_id, session_id=data["session_id"])
    if not runs:
        assert not server.follow_up_requests
        return
    [request] = server.follow_up_requests
    assert sum(len(m["content"]) for m in request["messages"]) < (context - request["max_tokens"]) * base.CHARS_PER_TOKEN
    last = next(m["content"] for m in reversed(server.requests[-1]["messages"]) if "danh sách giảng viên" in m["content"])
    assert "giảng viên viện AI UET" in last and prompts.LOOK_UP in last
