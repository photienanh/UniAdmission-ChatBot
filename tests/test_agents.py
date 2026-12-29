import asyncio
import json

import pytest

from tests.test_chat import ask
from uniadmission.agents import orchestrator, web_researcher
from uniadmission.database.repositories import chats
from uniadmission.llm import providers
from uniadmission.services import chat

LOOKUP = ("lookup_universities", {"schools": ["UET"], "sections": ["diem_chuan"]})


def last_results(messages):
    """Kết quả các tool ở cuối hội thoại mà LLM nhận được."""
    return [m.content for m in messages if m.type == "tool"]


async def test_agent_looks_again_when_result_is_not_enough(make_client, llm, knowledge):
    """Điểm khác với workflow: lượt sau dựa vào kết quả của lượt trước."""
    llm.turns = [
        [("lookup_universities", {"schools": ["FTU"], "sections": ["hoc_phi"]})],
        [("search_universities", {"queries": ["học phí"], "section": "hoc_phi"})],
        "UET 40 triệu",
    ]
    client = await make_client("alice")
    data, answer = await ask(client, text="Học phí FTU?")
    assert answer == "UET 40 triệu"
    assert "không có: Học phí" in last_results(llm.received[1])[0]
    assert "40 triệu" in last_results(llm.received[2])[1]
    assert [e["type"] for e in data["events"]] == ["start", *["step"] * 4, *["text"] * 3, "done"]

    bot = (await client.get(f"/session/{data['session_id']}/messages")).json()["messages"][1]
    assert bot["sources"] == data["sources"] and len(bot["sources"]) == 1
    assert [(s["label"], s["status"]) for s in bot["steps"]] == [
        ("Xem học phí của FTU", "done"), ("Tìm “học phí” trong học phí của các trường", "done")]


async def test_tools_in_one_turn_run_together(make_client, llm, knowledge, monkeypatch):
    barrier = asyncio.Barrier(2)
    real = orchestrator.UNIVERSITY_TOOLS[0].run

    async def run(self, ctx):
        await asyncio.wait_for(barrier.wait(), 2)
        return await real(self, ctx)

    monkeypatch.setattr(orchestrator.UNIVERSITY_TOOLS[0], "run", run)
    llm.turns = [[LOOKUP, ("lookup_universities", {"schools": ["FTU"], "sections": ["diem_chuan"]})]]
    data, _ = await ask(await make_client("alice"))
    assert len(data["sources"]) == 3
    first, second = last_results(llm.received[1])
    assert "Công nghệ" in first and "Ngoại thương" in second


async def test_delegates_to_web_agent(make_client, llm, knowledge, fake_web):
    llm.turns = [[("research_web", {"task": "Học bổng UET 2026"})], "Có học bổng"]
    llm.web_turns = [
        [("search_web", {"query": "học bổng UET"})],
        [("read_page", {"url": "https://uet.vnu.edu.vn/hb"}), ("read_page", {"url": "https://chet.example/x"})],
        "Báo cáo: 10 triệu",
    ]
    data, answer = await ask(await make_client("alice"), text="Học bổng?")
    assert answer == "Có học bổng"  # Chữ của agent con không lẫn vào câu trả lời
    assert fake_web == ["học bổng UET", "https://uet.vnu.edu.vn/hb", "https://chet.example/x"]
    assert llm.web_received[0][-1].content == "Học bổng UET 2026"
    assert last_results(llm.received[1]) == ["Báo cáo: 10 triệu"]
    assert [s["url"] for s in data["sources"]] == ["https://uet.vnu.edu.vn/hb"]
    steps = {e["label"]: e["status"] for e in data["events"] if e["type"] == "step"}
    assert steps["Đọc uet.vnu.edu.vn"] == "done" and steps["Đọc chet.example"] == "error"
    assert steps["Tìm thêm thông tin trên mạng"] == "done"


async def test_web_agent_needs_a_search_key(make_client, llm, fake_web, monkeypatch):
    client = await make_client("alice")
    await ask(client)
    monkeypatch.setattr(orchestrator.settings, "brave_api_key", "")
    await ask(client)
    assert ["research_web" in tools for tools in llm.tools] == [True, False]
    assert "không tìm được trên web" in llm.received[1][0].content


async def test_agent_must_answer_after_last_step(make_client, llm, knowledge):
    llm.turns = [[LOOKUP]] * 50
    _, answer = await ask(await make_client("alice"))
    assert answer == "hết lượt"
    assert llm.choices == ["auto"] * orchestrator.MAX_STEPS + ["none"]


async def test_agent_answers_when_time_is_up(make_client, llm, knowledge, monkeypatch):
    monkeypatch.setattr(orchestrator, "MAX_SECONDS", -1)
    llm.turns = [[LOOKUP]]
    _, answer = await ask(await make_client("alice"))
    assert answer == "hết lượt" and llm.choices == ["none"]


async def test_number_of_web_tasks_is_limited(make_client, llm, fake_web):
    llm.turns = [[("research_web", {"task": str(i)}) for i in range(5)], "xong"]
    await ask(await make_client("alice"))
    assert len(llm.web_received) == orchestrator.MAX_WEB_TASKS
    assert "hết số nhiệm vụ" in last_results(llm.received[1])[-1]


async def test_web_agent_is_also_limited(make_client, llm, fake_web):
    llm.turns = [[("research_web", {"task": "x"})]]
    llm.web_turns = [[("search_web", {"query": "x"})]] * 50
    await ask(await make_client("alice"))
    assert len(llm.web_received) == web_researcher.MAX_STEPS + 1


@pytest.mark.parametrize("call, message", [
    (("lookup_universities", {"schools": ["UET"], "sections": ["sai"]}), "Tham số không hợp lệ"),
    (("lookup_universities", '{"schools": ["UE'), "Tham số không hợp lệ"),  # JSON bị cắt
    (("khong_co", {}), "Không có tool"),
    (("read_page", {"url": "https://x"}), "Không có tool"),  # Tool của agent khác
    (("lookup_universities", {"schools": ["Trường Ma"], "sections": ["hoc_phi"]}), "không có trường"),
    (("find_majors", {}), "Cần ít nhất"),
    (("find_tuition", {}), "Cần ít nhất"),
])
async def test_tool_errors_go_back_to_the_model(make_client, llm, knowledge, call, message):
    llm.turns = [[call], "đã hiểu"]
    _, answer = await ask(await make_client("alice"))
    assert answer == "đã hiểu" and message in last_results(llm.received[1])[0]


async def test_crashing_tool_does_not_stop_the_agent(make_client, llm, knowledge, monkeypatch):
    async def run(self, ctx):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(orchestrator.UNIVERSITY_TOOLS[0], "run", run)
    llm.turns = [[LOOKUP], "vẫn trả lời"]
    data, answer = await ask(await make_client("alice"))
    assert answer == "vẫn trả lời" and "secret detail" not in str(llm.received[1]) + str(data)


async def test_text_before_tool_call_is_discarded(make_client, llm, knowledge):
    llm.turns = [["Để tôi xem nhé", LOOKUP], "27.1 điểm"]
    data, answer = await ask(await make_client("alice"))
    assert answer == "27.1 điểm" and "discard" in [e["type"] for e in data["events"]]
    assert (await chats.list_messages(data["session_id"]))[1].text == "27.1 điểm"


async def test_failed_provider_is_not_called_again_in_the_same_run(make_client, llm, knowledge, caplog):
    llm.failing = {"openai"}
    llm.turns = [[LOOKUP], [LOOKUP], "xong"]
    data, _ = await ask(await make_client("alice"))
    assert data["model_id"] == "deepseek:deepseek-flash"
    assert len([r for r in caplog.records if "openai lỗi" in r.message]) == 1


async def test_agent_stops_when_client_leaves(make_client, llm, knowledge, monkeypatch):
    stopped = asyncio.Event()

    async def run(self, ctx):
        try:
            await asyncio.sleep(30)
        finally:
            stopped.set()

    monkeypatch.setattr(orchestrator.UNIVERSITY_TOOLS[0], "run", run)
    from uniadmission.database.repositories import users
    await make_client("alice")
    llm.turns = [[LOOKUP]]
    events = chat.answer((await users.get_user("alice")).id, None, "hi", providers.PROVIDERS["openai"])
    async for event in events:
        if event["type"] == "step":
            break
    await events.aclose()
    await asyncio.wait_for(stopped.wait(), 2)


# --- MCP ---

async def test_mcp_server_exposes_the_same_tools(knowledge, fake_web):
    from mcp import Client
    from uniadmission.mcp_server import create_server

    async with Client(create_server()) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == {"lookup_universities", "find_majors", "find_tuition", "search_universities", "search_web", "read_page"}
        assert "sections" in tools["lookup_universities"].input_schema["required"]

        result = await client.call_tool("lookup_universities", LOOKUP[1])
        assert not result.is_error and "Trí tuệ nhân tạo 27.1" in result.content[0].text
        bad = await client.call_tool("lookup_universities", {"schools": ["Trường Ma"], "sections": ["hoc_phi"]})
        assert bad.is_error and "không có trường" in bad.content[0].text
        assert (await client.call_tool("find_majors", {"year": "x"})).is_error

        page = {"url": "https://uet.vnu.edu.vn/hb"}
        assert (await client.call_tool("read_page", page)).is_error
        await client.call_tool("search_web", {"query": "học bổng"})
        assert (await client.call_tool("read_page", page)).content[0].text == "Học bổng 10 triệu"


# --- Hội thoại có tool gửi tới provider thật (chặn ở tầng HTTP) ---

@pytest.mark.parametrize("provider_id", ["openai", "deepseek"])
async def test_tool_results_are_sent_in_provider_format(provider_id):
    import httpx
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from uniadmission.core.types import GenerationParams
    from uniadmission.llm import providers

    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(400, json={"error": {"message": "stop"}})

    conversation = [
        HumanMessage("hỏi"), AIMessage("", tool_calls=[{"name": LOOKUP[0], "args": LOOKUP[1], "id": "c1"}]),
        ToolMessage("kết quả", tool_call_id="c1")]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = providers.PROVIDERS[provider_id].build(GenerationParams(), http_async_client=client)
        with pytest.raises(Exception, match="stop"):
            async for _ in model.bind_tools(list(orchestrator.UNIVERSITY_TOOLS), tool_choice="none").astream(conversation):
                pass
    assert seen["tool_choice"] == "none" and len(seen["tools"]) == len(orchestrator.UNIVERSITY_TOOLS)
    if provider_id == "openai":
        assert [i.get("type") for i in seen["input"]][-2:] == ["function_call", "function_call_output"]
        assert seen["input"][-1]["call_id"] == "c1"
    else:
        assert seen["messages"][-2]["tool_calls"][0]["id"] == "c1" and seen["messages"][-1]["role"] == "tool"


async def test_agent_can_ask_back_and_continue_from_the_reply(make_client, llm, knowledge):
    llm.turns = ["Bạn hỏi trường nào?", [LOOKUP], "27.1 điểm"]
    client = await make_client("alice")
    data, answer = await ask(client, text="Điểm chuẩn bao nhiêu?")
    assert answer == "Bạn hỏi trường nào?" and data["sources"] == []
    _, answer = await ask(client, text="UET", session_id=data["session_id"])
    assert answer == "27.1 điểm"
    assert [m.content for m in llm.received[1][1:]] == ["Điểm chuẩn bao nhiêu?", "Bạn hỏi trường nào?", "UET"]
