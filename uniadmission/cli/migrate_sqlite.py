"""Chuyển người dùng và lịch sử chat từ SQLite của phiên bản cũ sang PostgreSQL.

    make migrate-sqlite SQLITE=app/instance/chatbot.db

File SQLite chỉ được đọc. Chạy lại không tạo bản ghi trùng.
"""

import argparse
import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.dialects.postgresql import insert

from uniadmission.database.connection import engine, run_migrations, session
from uniadmission.database.models import ChatMessage, ChatSession, User
from uniadmission.database.repositories.chats import TITLE_LENGTH

SOURCE_FIELDS = ("url", "title", "description", "text")


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def _json(value: str | None):
    return json.loads(value.replace("\\u0000", "")) if value else None


def _sources(row: sqlite3.Row) -> list[dict]:
    found = _json(row["web_sources"]) or _json(row["rag_sources"]) or []
    return [{field: source.get(field) or "" for field in SOURCE_FIELDS} for source in found]


def read_sqlite(path: Path) -> tuple[list[dict], list[dict], list[dict]]:
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    users = [dict(row) for row in db.execute(
        "SELECT id, role, username, email, password_hash, full_name FROM user")]
    messages = [
        {
            "id": row["id"], "session_id": row["session_id"], "role": row["role"],
            "text": row["text"].replace("\x00", ""), "model_id": row["model_id"],
            "sources": _sources(row), "params": _json(row["generation_params"]) or {},
            "created_at": _utc(row["timestamp"]),
        }
        for row in db.execute("SELECT * FROM chat_message ORDER BY timestamp")
    ]
    first_text: dict[str, str] = {}
    for message in messages:
        first_text.setdefault(message["session_id"], message["text"])
    sessions = [
        {
            "id": row["id"], "user_id": row["user_id"],
            "title": row["title"] or first_text[row["id"]][:TITLE_LENGTH],
            "created_at": _utc(row["created_at"]), "updated_at": _utc(row["updated_at"]),
        }
        # Phiên không có tin nhắn nào thì không có gì để chuyển
        for row in db.execute("SELECT * FROM chat_session") if row["id"] in first_text
    ]
    db.close()
    return users, sessions, messages


async def migrate(path: Path) -> dict[str, int]:
    """Trả về số bản ghi mới được thêm vào mỗi bảng."""
    await run_migrations()
    added = {}
    async with session() as db:
        for model, rows in zip((User, ChatSession, ChatMessage), read_sqlite(path)):
            added[model.__tablename__] = 0
            for start in range(0, len(rows), 200):
                result = await db.execute(
                    insert(model).values(rows[start:start + 200])
                    .on_conflict_do_nothing(index_elements=["id"]).returning(model.id))
                added[model.__tablename__] += len(result.all())
    return added


async def main() -> None:
    parser = argparse.ArgumentParser(description="Chuyển dữ liệu SQLite cũ sang PostgreSQL")
    parser.add_argument("path", type=Path)
    path = parser.parse_args().path
    if not path.is_file():
        parser.error(f"không tìm thấy {path}")
    added = await migrate(path)
    await engine.dispose()
    print("Đã thêm " + ", ".join(f"{count} {table}" for table, count in added.items()))


if __name__ == "__main__":
    asyncio.run(main())
