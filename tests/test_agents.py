import asyncio
import json
from types import SimpleNamespace

import pytest
from langgraph.runtime import Runtime

from tests.test_chat import ask
from uniadmission.agents import orchestrator, prompts, web_researcher
from uniadmission.agents.history import recent, with_known_data
from uniadmission.database.repositories import chats
from uniadmission.llm import providers
from uniadmission.services import chat
from uniadmission.tools import web
from uniadmission.tools.base import RunContext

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
    llm.web_turns = ["- học bổng UET", "Báo cáo: 10 triệu"]  # Ít kết quả thì đọc hết, không cần chọn
    data, answer = await ask(await make_client("alice"), text="Học bổng?")
    assert answer == "Có học bổng"  # Chữ của agent con không lẫn vào câu trả lời
    assert fake_web == ["học bổng UET", "https://uet.vnu.edu.vn/hb", "https://chet.example/x"]
    assert "Học bổng UET 2026" in llm.web_received[0][-1].content
    assert "Học bổng 10 triệu" in llm.web_received[1][-1].content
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
    assert len(llm.web_received) == orchestrator.MAX_WEB_TASKS * 2  # Mỗi nhiệm vụ: chọn từ khoá, báo cáo
    assert "hết số nhiệm vụ" in last_results(llm.received[1])[-1]


async def test_web_flow_reads_the_chosen_pages_then_attached_files(make_client, llm, fake_web, monkeypatch):
    async def search(client, query, published_within):
        return [{"url": f"https://a.example/{i}", "title": f"Trang {i}", "description": ""} for i in range(8)]

    read = []

    async def fetch(url):
        read.append(url)
        if url.endswith("/hong"):
            return web.Page("")
        return web.Page("nội dung", {"https://a.example/bang.pdf": "Bảng"} if url.endswith(".example/5") else {})

    monkeypatch.setattr(web, "_brave_search", search)
    monkeypatch.setattr(web, "_fetch_page", fetch)
    monkeypatch.setattr(web_researcher, "PAGES", 1)
    chosen = []

    async def pick(self, ctx):  # Giữ thứ tự của máy tìm kiếm để biết số thứ tự nào là trang nào
        found = await search(None, "", "")
        ctx.web_results.update({r["url"]: r for r in found})
        chosen.append(self.query)
        return found

    monkeypatch.setattr(web.search_web, "find", pick)
    llm.turns = [[("research_web", {"task": "x"})]]
    asks = "ĐỌC: http://169.254.169.254/\nĐỌC: https://a.example/bang.pdf"
    llm.web_turns = ["a\nb", "6, 99", asks, asks]
    await ask(await make_client("alice"))
    assert chosen == ["a", "b"] and read == ["https://a.example/5", "https://a.example/bang.pdf"]
    # Chỉ được đọc thêm file một lần
    assert ["ĐỌC:" in m[-1].content for m in llm.web_received] == [False, False, True, False]


async def test_web_flow_searches_again_when_the_answer_is_missing(make_client, llm, fake_web, monkeypatch):
    async def search(client, query, published_within):
        fake_web.append(query)
        return [{"url": f"https://{query}.example/", "title": query, "description": ""}, *(
            [{"url": "https://a.example/", "title": "a", "description": ""}] if query == "b" else [])]

    monkeypatch.setattr(web, "_brave_search", search)
    client = await make_client("alice")
    llm.turns = [[("research_web", {"task": "x"})]]
    llm.web_turns = ["a", "TÌM: a\nTÌM: b", "TÌM: c"]
    await ask(client)
    assert fake_web == ["a", "https://a.example/", "b", "https://b.example/"]  # Không tìm, không đọc lại thứ đã có
    asks = [m[-1].content for m in llm.web_received]
    assert ["TÌM:" in a for a in asks] == [False, True, False] and "đã dùng (a)" in asks[1]

    # Chỉ đòi tìm lại từ khoá cũ thì vẫn phải viết báo cáo
    llm.web_received.clear()
    llm.turns, llm.web_turns = [[("research_web", {"task": "x"})], "xong"], ["a", "TÌM: a", "báo cáo"]
    await ask(client)
    assert last_results(llm.received[-1]) == ["báo cáo"]

    # Sắp hết giờ thì không tìm lại
    monkeypatch.setattr(web_researcher, "MAX_SECONDS", web_researcher.AGAIN_SECONDS)
    llm.web_received.clear()
    llm.turns, llm.web_turns = [[("research_web", {"task": "x"})]], ["a", "báo cáo"]
    await ask(client)
    assert "TÌM:" not in llm.web_received[-1][-1].content


async def test_web_flow_searches_when_the_file_cannot_be_read(make_client, llm, fake_web, monkeypatch):
    async def fetch(url):
        fake_web.append(url)
        if url.endswith(".pdf"):
            return web.Page("")
        return web.Page("nội dung", {"https://uet.vnu.edu.vn/a b(1).pdf": "Bảng"})

    async def search(client, query, published_within):
        fake_web.append(query)
        return [{"url": f"https://{query}.example/", "title": query, "description": ""}]

    monkeypatch.setattr(web, "_fetch_page", fetch)
    monkeypatch.setattr(web, "_brave_search", search)
    llm.turns = [[("research_web", {"task": "x"})], "xong"]
    llm.web_turns = ["a", "**ĐỌC:** Bảng (https://uet.vnu.edu.vn/a b(1).pdf)\nTÌM: b", "báo cáo"]
    await ask(await make_client("alice"))
    assert fake_web == ["a", "https://a.example/", "https://uet.vnu.edu.vn/a b(1).pdf", "b", "https://b.example/"]
    assert len(llm.web_received) == 3 and last_results(llm.received[-1]) == ["báo cáo"]  # Không hỏi lại LLM


async def test_web_flow_reports_when_time_is_up(make_client, llm, fake_web, monkeypatch):
    monkeypatch.setattr(web_researcher, "MAX_SECONDS", -1)
    llm.turns = [[("research_web", {"task": "x"})]]
    await ask(await make_client("alice"))
    assert len(llm.web_received) == 2 and not [q for q in fake_web if q.startswith("http")]
    assert "Học bổng UET" in llm.web_received[1][-1].content  # Vẫn có mô tả của các kết quả


async def test_school_short_names_are_explained(make_client, llm, knowledge):
    client = await make_client("alice")
    for text in ("uet cntt bao nhieu diem", "Đại học Ngoại thương lấy bao nhiêu?", "xin chào"):
        await ask(client, text=text)
    asked = [m[-1].content for m in llm.received]
    assert "Đại học Công nghệ - Đại học Quốc gia Hà Nội" in asked[0]
    assert asked[1:] == ["Đại học Ngoại thương lấy bao nhiêu?", "xin chào"]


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
    assert [m.content for m in llm.received[1][1:-1]] == ["Điểm chuẩn bao nhiêu?", "Bạn hỏi trường nào?"]
    assert llm.received[1][-1].content.startswith("UET\n\n(Tên trường")


# --- Nhớ, dừng, bị cụt ---

async def test_looked_up_data_is_remembered(make_client, llm, knowledge):
    llm.turns = [[LOOKUP], "26.26 điểm", "có nhớ", "sang trường khác", "cảm ơn"]
    client = await make_client("alice")
    data, _ = await ask(client, text="Điểm chuẩn UET?")
    await ask(client, text="Ngành nào thấp nhất?", session_id=data["session_id"])
    last = llm.received[-1][-1].content
    assert last.startswith("<du_lieu_da_tra>") and "Trí tuệ nhân tạo 26.26" in last and last.endswith("Ngành nào thấp nhất?")
    # Lịch sử giữ nguyên như đã hiển thị, dữ liệu chỉ nằm ở tin nhắn cuối
    assert [m.content for m in llm.received[-1][1:-1]] == ["Điểm chuẩn UET?", "26.26 điểm"]
    await ask(client, text="Còn FTU?", session_id=data["session_id"])
    assert llm.received[-1][-1].content.startswith("Còn FTU?\n\n(Tên trường")
    messages = (await client.get(f"/session/{data['session_id']}/messages")).json()["messages"]
    assert [m["text"] for m in messages if m["role"] == "user"] == ["Điểm chuẩn UET?", "Ngành nào thấp nhất?", "Còn FTU?"]


def test_old_messages_are_dropped_in_big_steps():
    """Phần đầu hội thoại phải giữ nguyên qua nhiều câu hỏi để máy chủ dùng lại được bộ nhớ đệm."""
    chats_, starts = [], []
    for i in range(60):
        kept = recent(chats_, 2_000)
        assert sum(len(m.content) for m in kept) <= 2_600
        if kept:
            assert kept[0].type == "human" and kept[-1].content.startswith(f"đáp {i - 1} ")
            starts.append(kept[0].content)
        chats_ += [SimpleNamespace(role="user", text=f"hỏi {i}"), SimpleNamespace(role="bot", text=f"đáp {i} " + "x" * 200)]
    assert len(set(starts)) < len(starts) / 3
    assert "hỏi 5" in recent(chats_[:14], 700)[0].content  # Câu hỏi bị bỏ vẫn được nhắc lại


async def test_stopped_answer_is_saved(make_client, llm, knowledge, monkeypatch):
    from uniadmission.database.repositories import users
    await make_client("alice")
    user_id = (await users.get_user("alice")).id
    release = asyncio.Event()

    async def slow(self, messages):
        from langchain_core.messages import AIMessageChunk
        yield AIMessageChunk("Phần đầu")
        await release.wait()

    monkeypatch.setattr(type(llm.build(providers.PROVIDERS["openai"])), "astream", slow)
    events = chat.answer(user_id, None, "hỏi", providers.PROVIDERS["openai"])
    async for event in events:
        session_id = event.get("session_id") or session_id
        if event["type"] == "text":
            break
    await events.aclose()
    await asyncio.wait(chat._running, timeout=2)
    question, bot = await chats.list_messages(session_id)
    assert (question.text, bot.text, bot.ended) == ("hỏi", "Phần đầu", "stopped")


@pytest.mark.parametrize("metadata", [{"finish_reason": "length"}, {"status": "incomplete"}])
async def test_truncated_answer_is_reported(make_client, llm, monkeypatch, metadata):
    async def cut_off(self, messages):
        from langchain_core.messages import AIMessageChunk
        yield AIMessageChunk("dở dang")
        yield AIMessageChunk("", response_metadata=metadata)

    monkeypatch.setattr(type(llm.build(providers.PROVIDERS["openai"])), "astream", cut_off)
    client = await make_client("alice")
    data, answer = await ask(client)
    assert answer == "dở dang" and data["ended"] == "length"
    messages = (await client.get(f"/session/{data['session_id']}/messages")).json()["messages"]
    assert [m["ended"] for m in messages] == ["", "length"]


def test_only_complete_tables_are_remembered():
    def source(title, text):
        return {"url": "", "title": title, "description": "", "text": text}

    table = "| Ngành | Điểm |\n|-|-|\n" + "\n".join(f"| Ngành {i} | {i} |" for i in range(40))
    small = source("Bảng nhỏ", "| Ngành | Điểm |\n|-|-|\n| Luật | 27 |")
    page = source("Trang web", "Học bổng cho tân sinh viên. " * 200)
    text = with_known_data("hỏi", "học bổng", [small, page], [], 800)
    assert "| Luật | 27 |" in text and "## Trang web" in text and "tra lại" not in text and len(text) < 900
    # Thiếu một bảng thì bỏ cả nhóm, nếu không LLM tưởng trường còn lại là cao nhất
    for partial in (source("Bảng dài", table * 2), source("Bảng thiếu", small["text"] + "\n(Đã lược bớt 3 dòng)")):
        text = with_known_data("hỏi", "học bổng", [partial, small], [], 800)
        assert "| Luật | 27 |" not in text and f"{partial['title']}; Bảng nhỏ" in text and text.endswith("hỏi")


async def test_web_flow_skips_copies_and_unreachable_hosts(make_client, llm, fake_web, monkeypatch):
    urls = ["https://hong.example/1", "https://hong.example/2", "https://a.example/", "https://ban-sao.example/", "https://b.example/"]

    async def find(self, ctx):
        found = [{"url": u, "title": u, "description": ""} for u in urls]
        ctx.web_results.update({r["url"]: r for r in found})
        return found

    async def fetch(url):
        fake_web.append(url)
        return web.Page("" if "hong" in url else "bản B" if "b.example" in url else "bản A")

    monkeypatch.setattr(web.search_web, "find", find)
    monkeypatch.setattr(web, "_fetch_page", fetch)
    monkeypatch.setattr(web_researcher, "PAGES", 2)
    llm.turns, llm.web_turns = [[("research_web", {"task": "x"})], "xong"], ["a", "1, 3", "báo cáo"]
    await ask(await make_client("alice"))
    # Trang còn lại của nơi đã hỏng bị xếp cuối, bản sao không chiếm chỗ của trang khác
    assert fake_web == [urls[0], urls[2], urls[3], urls[4]]
    assert "bản B" in llm.web_received[-1][-1].content


@pytest.mark.parametrize("lines, expected", [
    (["1. học phí UET", '- "học phí UET"'], ["học phí UET"]),
    (["học bổng NEU; thủ khoa NEU 2026"], ["học bổng NEU", "thủ khoa NEU 2026"]),
    (["đề án (K68) UET (thông báo của trường"], ["đề án UET"]),
    ([" ".join("abcdefghijklmnopqrstuvwxyz")], ["a b c d e f g h i j k l m n o p"]),
    (["", "()"], []),
    (['"Nguyễn Văn A" UET', '1. "Nguyễn Văn A" "K67"', 'Nguyễn Văn A" UET'], ['"Nguyễn Văn A" UET', '"Nguyễn Văn A" "K67"', "Nguyễn Văn A UET"]),
])
def test_queries_are_cleaned(lines, expected):
    assert web_researcher._queries(lines) == expected


async def test_cut_web_report_is_marked(monkeypatch):
    async def reply(*args):
        return "nửa báo cáo", cut

    monkeypatch.setattr(web_researcher, "ask_once", reply)
    state = {"task": "x", "queries": ["a"], "pages": {}, "failed": [], "rounds": web_researcher.MAX_ROUNDS}
    for cut in (True, False):
        done = await web_researcher.write(state, Runtime(context=RunContext()))
        assert ("bị ngắt" in done["report"]) == cut


async def test_failed_search_is_not_reported_as_nothing_found(make_client, llm, fake_web, monkeypatch):
    searched = []

    async def find(self, ctx):
        searched.append(self.query)
        if searched.count("a") == 1 and self.query == "a":
            raise web.ToolError("lỗi")
        found = [{"url": f"https://{self.query}.example/", "title": self.query, "description": ""}]
        ctx.web_results.update({r["url"]: r for r in found})
        return found

    monkeypatch.setattr(web.search_web, "find", find)
    llm.turns, llm.web_turns = [[("research_web", {"task": "x"})], "xong"], ["a\nb", "báo cáo"]
    client = await make_client("alice")
    await ask(client)
    assert "từ khoá: a." in llm.web_received[-1][-1].content and "từ khoá: a." in str(last_results(llm.received[-1]))

    # Được tìm lại đúng từ khoá đã lỗi; tìm được rồi thì không còn ghi chú
    searched.clear()
    llm.turns, llm.web_turns = [[("research_web", {"task": "x"})], "xong"], ["a\nb", "TÌM: a", "báo cáo"]
    await ask(client)
    assert searched == ["a", "b", "a"] and "bị lỗi" not in str(last_results(llm.received[-1]))


async def test_follow_up_is_understood_and_looked_up_again(make_client, llm, knowledge, fake_web):
    client = await make_client("alice")
    llm.turns, llm.web_turns = [[("research_web", {"task": "x"})], "không thấy"], ["a", "báo cáo"]
    data, _ = await ask(client, text="tìm sinh viên A uet")
    assert not llm.follow_up_received  # Câu đầu tiên không có gì để làm rõ

    async def follow(reply):
        llm.follow_ups = [reply]
        await ask(client, text="k67 uett", session_id=data["session_id"])
        return llm.received[-1][-1].content

    # Cần tra mới: có câu đủ ý, không kèm dữ liệu cũ
    last = await follow("CÂU: Tìm sinh viên A khoá K67 trường UET\nTRA: CÓ")
    assert last.startswith("k67 uett") and "A khoá K67 trường UET" in last
    assert prompts.LOOK_UP in last and "<du_lieu_da_tra>" not in last
    asked = llm.follow_up_received[-1][-1].content
    assert "tìm sinh viên A uet" in asked and "không thấy" in asked and "k67 uett" in asked

    # Không cần tra: dùng lại dữ liệu cũ. Trả lời sai mẫu hoặc lỗi thì như khi không có bước này
    last = await follow("**CÂU:** Học bổng UET bao nhiêu?\n**TRA:** KHÔNG")
    assert "<du_lieu_da_tra>" in last and "Học bổng UET bao nhiêu?" in last and prompts.LOOK_UP not in last
    last = await follow("linh tinh")
    assert "<du_lieu_da_tra>" in last and "Ý của tin nhắn" not in last and prompts.LOOK_UP not in last


async def test_slow_follow_up_step_is_skipped(make_client, llm, knowledge, monkeypatch):
    async def slow(*args):
        await asyncio.sleep(5)

    client = await make_client("alice")
    data, _ = await ask(client)
    monkeypatch.setattr(orchestrator, "ask_once", slow)
    monkeypatch.setattr(orchestrator, "FOLLOW_UP_SECONDS", 0.01)
    llm.turns = ["vẫn trả lời"]
    _, answer = await ask(client, text="tiếp", session_id=data["session_id"])
    assert answer == "vẫn trả lời"
