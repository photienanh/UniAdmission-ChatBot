import json
from datetime import datetime

import httpx
import pytest
from langchain_core.messages import AIMessage

from tests.test_agents import LOOKUP
from tests.test_chat import ask
from uniadmission.cli.usage import summarize
from uniadmission.core.config import settings
from uniadmission.database.repositories import chats
from uniadmission.llm import providers
from uniadmission.llm.usage import add_reply, new_usage, total_cost


async def test_tokens_are_saved_for_each_agent(make_client, llm, fake_web, knowledge):
    llm.usage = (100, 60, 7)
    llm.turns = [[LOOKUP], [("research_web", {"task": "a"}), ("research_web", {"task": "b"})], "xong"]
    data, _ = await ask(await make_client("alice"))
    question, answer = await chats.list_messages(data["session_id"])
    assert question.usage == {}
    # GPT-6 Luna: input 0,1, cache 0,01, output 0,5 USD mỗi triệu token; mỗi lượt là 40 mới, 60 cache, 7 output
    once = 8.1e-6
    web = {"calls": 2, "measured": 2, "input": 200, "cached": 120, "output": 14, "cost": pytest.approx(2 * once)}
    assert answer.usage == {
        "Điều phối": {"calls": 3, "measured": 3, "input": 300, "cached": 180, "output": 21, "cost": pytest.approx(3 * once)},
        "Tìm web: từ khoá": web, "Tìm web: báo cáo": web}
    assert question.cost_usd is None and float(answer.cost_usd) == pytest.approx(7 * once, abs=1e-6)
    lines = summarize(await chats.list_usage(1))
    assert any(line.split()[:4] == ["Tìm", "web:", "báo", "cáo"] and "0.0000" in line for line in lines)
    assert any("có tìm web" in line for line in lines)


@pytest.mark.parametrize("now, times", [
    ("2026-12-31T06:00", 2), ("2026-12-31T09:59", 2), ("2026-12-31T10:00", 1), ("2026-12-31T04:30", 1),
    ("2027-01-02T07:00", 1)])  # Thứ Bảy
def test_prices(monkeypatch, now, times):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(now).replace(tzinfo=tz)

    monkeypatch.setattr(providers, "datetime", Clock)
    million = 1_000_000
    assert providers.PROVIDERS["deepseek"].price(3 * million, million, million) == pytest.approx((0.3 + 0.003 + 0.6) * times)
    assert providers.PROVIDERS["openai"].price(3 * million, million, 0, million) == pytest.approx(0.1 + 0.01 + 0.125)


async def test_openrouter_reports_the_real_cost(monkeypatch):
    monkeypatch.setattr(settings, "openrouter_api_key", "test")

    def chunk(**fields):
        return "data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m", **fields}) + "\n\n"

    usage = {"prompt_tokens": 100, "completion_tokens": 5, "total_tokens": 105, "prompt_tokens_details": {"cached_tokens": 40}, "cost": 0.00123}
    ending = {"index": 0, "delta": {"content": ""}, "finish_reason": "stop"}
    for last in ([chunk(choices=[ending]), chunk(choices=[], usage=usage)], [chunk(choices=[ending], usage=usage)]):
        body = "".join([chunk(choices=[{"index": 0, "delta": {"role": "assistant", "content": "chào"}}]), *last, "data: [DONE]\n\n"])

        def handler(request):
            return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

        openrouter = providers.PROVIDERS["openrouter"]
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            reply = None
            async for part in openrouter.build(http_async_client=client).astream("hỏi"):
                reply = part if reply is None else reply + part
        used = new_usage()
        add_reply(used, openrouter, reply)
        assert reply.text == "chào"
        assert used == {"calls": 0, "measured": 1, "input": 100, "cached": 40, "output": 5, "cost": 0.00123}

    # Không stream: cách đọc PDF scan
    answer = {"id": "x", "object": "chat.completion", "created": 0, "model": "m", "usage": usage,
              "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "chào"}}]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=answer))) as client:
        reply = await openrouter.build(http_async_client=client, stream_usage=False).ainvoke("hỏi")
    used = new_usage()
    add_reply(used, openrouter, reply)
    assert used["cost"] == 0.00123


def test_unknown_prices_are_left_empty():
    reply = AIMessage("a", usage_metadata={"input_tokens": 10, "output_tokens": 1, "total_tokens": 11})
    used = new_usage()
    add_reply(used, providers.ServerProvider(id="server", label="", model="", base_url=""), reply)
    assert used["cost"] is None and total_cost({"Điều phối": used}) is None
    assert total_cost({"Điều phối": used, "Đọc PDF scan": {**used, "cost": 0.5}}) == 0.5
    old = {"calls": 1, "measured": 1, "input": 10, "cached": 0, "output": 1}  # Lưu từ trước khi có giá
    assert summarize([("m", {"Điều phối": old}, [])])[2].split()[-2:] == ["-", "10"]


async def test_summary(make_client, llm, knowledge):
    client = await make_client("alice")
    assert summarize(await chats.list_usage(1)) == ["Chưa có câu trả lời nào được ghi số token."]
    llm.usage, llm.turns = (1000, 400, 10), [[LOOKUP], "xong"]
    await ask(client)
    llm.usage = None  # Máy chủ không báo số token
    await ask(client)
    lines = [line.split() for line in summarize(await chats.list_usage(1))]
    assert lines[2] == ["tất", "cả", "2", "3", "1,200", "800", "20", "0.0001", "1,000"]
    assert lines[3][:3] == ["(1", "lượt", "không"]
    assert lines[4][-6:] == ["1", "0", "0", "0", "0.0000", "0"] and lines[5][-6:] == ["2", "1,200", "800", "20", "0.0001", "2,000"]


def test_scanned_files_are_counted_separately():
    used = {"calls": 1, "measured": 1, "input": 50, "cached": 0, "output": 5}
    lines = summarize([("openai:gpt", {"Điều phối": used, "Đọc PDF scan": {**used, "calls": 8, "measured": 8, "input": 900}}, [])])
    scan = lines[lines.index("Đọc PDF scan") + 2].split()
    assert scan[2:5] == ["1", "8", "900"] and lines[lines.index("openai:gpt") + 2].split()[2:5] == ["1", "1", "50"]
