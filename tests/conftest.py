"""Test chạy trên database riêng `<POSTGRES_DB>_test`, không gọi LLM, web hay tải model embedding."""

import asyncio
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path

import httpx
import psycopg
import pytest
import pytest_asyncio

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Biến môi trường được ưu tiên hơn .env, nên key thật trong .env không bị dùng tới
os.environ.update({
    "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-for-hs256",
    "OPENAI_API_KEY": "test", "DEEPSEEK_API_KEY": "test", "OPENROUTER_API_KEY": "",
    "LLM_PROVIDER": "openai", "BRAVE_API_KEY": "", "ALLOW_PRIVATE_MODEL_SERVERS": "false",
    "IS_DEVELOPMENT": "false",
})

from uniadmission.core.config import settings  # noqa: E402

MAIN_DB = settings.postgres_db
settings.postgres_db = TEST_DB = f"{MAIN_DB}_test{os.getenv('PYTEST_XDIST_WORKER', '')}"

from uniadmission.agents import prompts  # noqa: E402
from uniadmission.api import limits  # noqa: E402
from uniadmission.api.main import app  # noqa: E402
from uniadmission.cli.import_universities import tuition_rows  # noqa: E402
from uniadmission.database.connection import engine, run_migrations, session  # noqa: E402
from uniadmission.database.repositories import universities, users  # noqa: E402
from uniadmission.llm import embeddings, providers  # noqa: E402
from uniadmission.rag.text import search_key, terms  # noqa: E402
from uniadmission.services import model_servers  # noqa: E402
from uniadmission.tools import web  # noqa: E402
from sqlalchemy import text  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def database():
    params = {
        "host": settings.postgres_host, "port": settings.postgres_port, "dbname": MAIN_DB,
        "user": settings.postgres_user, "password": settings.postgres_password,
    }
    with psycopg.connect(**params, autocommit=True, connect_timeout=5) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{TEST_DB}"')

    async def migrate():
        await run_migrations()
        await engine.dispose()

    asyncio.run(migrate())
    yield
    with psycopg.connect(**params, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE "{TEST_DB}" WITH (FORCE)')


@pytest_asyncio.fixture(autouse=True)
async def clean_state(monkeypatch):
    async with session() as db:
        assert await db.scalar(text("SELECT current_database()")) == TEST_DB
        await db.execute(text("TRUNCATE users, universities, pdf_texts CASCADE"))
    model_servers._statuses.clear()
    web._found.clear()
    web._pages.clear()
    for limit in (limits.password_by_account, limits.password_by_ip, limits.register_by_ip, limits.chat_by_user):
        limit.clear()
    # Mỗi test có event loop riêng, khoá của lần trước không dùng lại được
    monkeypatch.setattr(web, "_brave_lock", asyncio.Lock())
    monkeypatch.setattr(embeddings, "_encode", lambda texts: [fake_vector(t) for t in texts])
    yield
    await engine.dispose()


def fake_vector(text: str) -> list[float]:
    """Vector xác định từ các từ trong văn bản: càng nhiều từ chung càng gần nhau."""
    vector = [0.0] * 384
    for word in text.lower().replace("|", " ").split():
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 384] += 1
    norm = sum(x * x for x in vector) ** 0.5 or 1
    return [x / norm for x in vector]


@pytest_asyncio.fixture
async def make_client():
    clients = []

    async def factory(username=None):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test")
        clients.append(client)
        if username:
            await users.create_user(username, f"{username}@example.com", username, "password")
            response = await client.post("/api/auth/login", json={"username": username, "password": "password"})
            assert response.status_code == 200
        return client

    yield factory
    for client in clients:
        await client.aclose()


class FakeLLM:
    """Thay các provider thật bằng kịch bản.

    Mỗi lượt là một chuỗi (câu trả lời) hoặc danh sách `(tool, tham số)`; hết kịch bản thì trả lời "xin chào".
    Luồng tìm web có kịch bản riêng (từ khoá, số thứ tự trang cần đọc, rồi báo cáo), nhận ra qua system prompt.
    """

    def __init__(self):
        self.usage = None  # (input, cache, output) mà mỗi lượt báo về
        self.turns, self.web_turns = [], []
        self.received, self.web_received = [], []
        self.follow_ups, self.follow_up_received = [], []  # Bước làm rõ câu hỏi nối tiếp; hết kịch bản thì bị bỏ qua
        self.tools, self.choices = [], []  # Tên tool và tool_choice ở từng lượt của agent điều phối
        self.failing = set()

    def build(self, provider, params=None, **kwargs):
        return FakeModel(self, provider.id)


class FakeModel:
    def __init__(self, llm, provider_id):
        self.llm, self.provider_id = llm, provider_id
        self.names, self.choice = [], None

    def bind_tools(self, tools, tool_choice):
        self.names, self.choice = [t.__name__ for t in tools], tool_choice
        return self

    async def astream(self, messages):
        from langchain_core.messages import AIMessageChunk
        llm = self.llm
        if self.provider_id in llm.failing:
            raise RuntimeError("secret detail")
        if messages[0].content == prompts.web_researcher():
            turns, received = llm.web_turns, llm.web_received
        elif messages[0].content == prompts.FOLLOW_UP:
            turns, received = llm.follow_ups or [""], llm.follow_up_received
        else:
            turns, received = llm.turns, llm.received
            llm.tools.append(self.names)
            llm.choices.append(self.choice)
        received.append(list(messages))
        turn = turns.pop(0) if turns else "xin chào"
        if llm.usage:
            sent, cached, written = llm.usage
            yield AIMessageChunk("", usage_metadata={
                "input_tokens": sent, "output_tokens": written, "total_tokens": sent + written,
                "input_token_details": {"cache_read": cached}})
        if self.choice == "none" and not isinstance(turn, str):
            turn = "hết lượt"
        if isinstance(turn, str):
            for word in turn.split(" ")[:-1]:
                yield AIMessageChunk(word + " ")
            yield AIMessageChunk(turn.split(" ")[-1])
            return
        for index, call in enumerate(turn):
            if isinstance(call, str):  # Lời dẫn trước khi gọi tool
                yield AIMessageChunk(call)
                continue
            name, args = call
            args = args if isinstance(args, str) else json.dumps(args)
            for part, chunk_name in ((args[:5], name), (args[5:], None)):
                yield AIMessageChunk("", tool_call_chunks=[{
                    "name": chunk_name, "args": part, "id": f"call-{index}" if chunk_name else None,
                    "index": index, "type": "tool_call_chunk"}])


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(providers.LLMProvider, "build", lambda self, params=None, **kw: fake.build(self, params, **kw))
    return fake


@pytest_asyncio.fixture
async def knowledge():
    """Kho tri thức nhỏ: UET có đủ điểm chuẩn, FTU không có học phí."""
    names = [("QHI", "UET", "Đại học Công nghệ - Đại học Quốc gia Hà Nội", ["đại học công nghệ"]),
             ("NTH", "FTU", "Đại học Ngoại thương", []), ("CDX", "", "Cao đẳng X", [])]
    rows = [(1, "diem_chuan", "CNTT 27.8 | Trí tuệ nhân tạo 27.1"), (2, "diem_chuan", "Kinh tế đối ngoại 28.1"),
            (1, "hoc_phi", "Học phí 40 triệu mỗi năm"), (3, "hoc_phi", "Miễn học phí nghề Hàn")]
    old, new = date(2025, 8, 1), date(2026, 12, 29)
    sections = [
        {"id": i, "university_id": u, "section": s, "content": c, "collected": d, "year": y,
         "url": f"https://nguon/{d.year}"}
        for i, (u, s, c, d, y) in enumerate([*((u, s, c, old, None) for u, s, c in rows),
                                             (1, "diem_chuan", "Năm 2026: Trí tuệ nhân tạo 26.26", new, 2026)], 1)]
    await universities.replace_all(
        [{"id": i, "code": c, "acronym": a, "name": n, "aliases": s, "provinces": ["Huế" if i == 3 else "Hà Nội"]}
         for i, (c, a, n, s) in enumerate(names, 1)],
        sections,
        [{"university_id": u, "major": m, "major_key": search_key(m), "subjects": t, "method": w, "year": y, "score": p, "note": ""}
         for u, m, t, w, y, p in [
            (1, "Công nghệ thông tin", "A00; A01", "Điểm thi THPT", 2026, 25),
            (1, "Công nghệ thông tin", "Q00", "Điểm ĐGNL HSA", 2026, 94),
            (1, "Công nghệ Thông tin", "", "Điểm thi THPT", 2025, 28.19),
            (1, "Trí tuệ nhân tạo", "A00; A01", "Điểm thi THPT", 2026, 26.26),
            (2, "Kinh tế đối ngoại", "A00; D01", "Điểm thi THPT", 2026, 28.1),
            (2, "Kinh tế quốc tế", "", "Điểm thi THPT", 2026, 34.5),
            (3, "Kế toán", "", "Điểm thi THPT", 2024, 15)]],
        [{"university_id": u, **row} for u, fees in {
            1: [{"program": "Công nghệ thông tin", "unit": "năm", "fee": 40_000_000, "year": 2024},
                {"program": "Các ngành khác", "unit": "tín chỉ", "fee": 500_000, "broad": True}],
            2: [{"program": "Mọi ngành", "unit": "tháng", "fee": 2_000_000, "year": 2024, "broad": True},
                {"program": "Mọi ngành", "unit": "tháng", "fee": [2_200_000, 2_500_000], "year": 2025, "broad": True},
                {"program": "Mọi ngành", "unit": "tháng", "fee": 9_000_000, "year": 2099, "broad": True}],
            3: [{"program": "Hàn", "unit": "năm", "fee": 0}]}.items() for row in tuition_rows(fees)],
        [{"section_id": s["id"], "topics": ["nganh_dao_tao" if s["section"] == "diem_chuan" else s["section"]],
          "label": "Nội dung", "content": s["content"], "terms": terms(s["content"]),
          "embedding": fake_vector(s["content"])} for s in sections],
    )


@pytest.fixture
def fake_web(monkeypatch):
    """Thay Brave và việc tải trang; trả về danh sách từ khoá và URL đã nhận."""
    seen = []

    async def search(client, query, published_within):
        seen.append(query)
        return [{"url": "https://uet.vnu.edu.vn/hb", "title": "Học bổng UET", "description": "mô tả"},
                {"url": "https://chet.example/x", "title": "Trang hỏng", "description": "mô tả"}]

    async def fetch(url):
        seen.append(url)
        if "chet" in url:
            raise httpx.ConnectError("chết")
        return web.Page("Học bổng 10 triệu")

    monkeypatch.setattr(settings, "brave_api_key", "key")
    monkeypatch.setattr(web, "_brave_search", search)
    monkeypatch.setattr(web, "_fetch_page", fetch)
    return seen
