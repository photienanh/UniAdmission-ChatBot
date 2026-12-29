import sqlite3

from werkzeug.security import generate_password_hash

from uniadmission.cli.migrate_sqlite import migrate
from uniadmission.database.repositories import chats

IDS = [f"00000000-0000-4000-8000-00000000000{i}" for i in range(6)]


async def test_old_data_is_usable_after_migration(tmp_path, make_client):
    path = tmp_path / "chatbot.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE user (id, role, username, email, password_hash, full_name);
        CREATE TABLE chat_session (id, user_id, title, created_at, updated_at);
        CREATE TABLE chat_message (id, session_id, role, text, timestamp, model_id, web_sources, rag_sources,
                                   generation_params, extra_data);
    """)
    db.execute("INSERT INTO user VALUES (?, 'user', 'old', 'old@example.com', ?, 'Old')",
               (IDS[0], generate_password_hash("mật khẩu cũ")))
    when = "2025-08-18 09:02:4{}.000000"
    for session_id in IDS[1:3]:  # phiên thứ hai không có tin nhắn
        db.execute("INSERT INTO chat_session VALUES (?, ?, NULL, ?, ?)", (session_id, IDS[0], when.format(0), when.format(3)))
    source = '[{"url": "u", "title": "t", "text": "\\u0000x"}]'
    db.execute("INSERT INTO chat_message VALUES (?, ?, 'bot', 'đáp', ?, 'm', '[]', ?, '{}', '{}')",
               (IDS[4], IDS[1], when.format(2), source))
    db.execute("INSERT INTO chat_message VALUES (?, ?, 'user', 'hỏi', ?, 'm', '[]', '[]', '{\"k_pages\": 0}', '{}')",
               (IDS[3], IDS[1], when.format(1)))
    db.commit()
    db.close()

    assert await migrate(path) == {"users": 1, "chat_sessions": 1, "chat_messages": 2}
    assert await migrate(path) == {"users": 0, "chat_sessions": 0, "chat_messages": 0}

    client = await make_client()
    login = await client.post("/api/auth/login", json={"username": "old", "password": "mật khẩu cũ"})
    assert login.status_code == 200
    assert [s["title"] for s in (await client.get("/sessions")).json()] == ["hỏi"]
    messages = await chats.list_messages(IDS[1])
    assert [m.text for m in messages] == ["hỏi", "đáp"]
    assert messages[1].sources == [{"url": "u", "title": "t", "description": "", "text": "x"}]
    assert messages[0].created_at.isoformat() == "2025-08-18T09:02:41+00:00"
