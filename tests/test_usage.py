from tests.test_agents import LOOKUP
from tests.test_chat import ask
from uniadmission.cli.usage import summarize
from uniadmission.database.repositories import chats


async def test_tokens_are_saved_for_each_agent(make_client, llm, fake_web, knowledge):
    llm.usage = (100, 60, 7)
    llm.turns = [[LOOKUP], [("research_web", {"task": "a"}), ("research_web", {"task": "b"})], "xong"]
    data, _ = await ask(await make_client("alice"))
    question, answer = await chats.list_messages(data["session_id"])
    assert question.usage == {}
    assert answer.usage == {
        "Điều phối": {"calls": 3, "measured": 3, "input": 300, "cached": 180, "output": 21},
        "Tìm web": {"calls": 2, "measured": 2, "input": 200, "cached": 120, "output": 14}}


async def test_summary(make_client, llm, knowledge):
    client = await make_client("alice")
    assert summarize(await chats.list_usage(1)) == ["Chưa có câu trả lời nào được ghi số token."]
    llm.usage, llm.turns = (1000, 400, 10), [[LOOKUP], "xong"]
    await ask(client)
    llm.usage = None  # Máy chủ không báo số token
    await ask(client)
    lines = [line.split() for line in summarize(await chats.list_usage(1))]
    assert lines[2] == ["tất", "cả", "2", "3", "1,200", "800", "20", "1,000"]
    assert lines[3][:3] == ["(1", "lượt", "không"]
    assert lines[4][-6:] == ["1", "1", "0", "0", "0", "0"] and lines[5][-6:] == ["1", "2", "1,200", "800", "20", "2,000"]


def test_scanned_files_are_counted_separately():
    used = {"calls": 1, "measured": 1, "input": 50, "cached": 0, "output": 5}
    lines = summarize([("openai:gpt", {"Điều phối": used, "Đọc PDF scan": {**used, "calls": 8, "measured": 8, "input": 900}}, [])])
    scan = lines[lines.index("Đọc PDF scan") + 2].split()
    assert scan[2:5] == ["1", "8", "900"] and lines[lines.index("openai:gpt") + 2].split()[2:5] == ["1", "1", "50"]
