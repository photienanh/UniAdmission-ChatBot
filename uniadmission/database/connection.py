"""Engine PostgreSQL và bộ chạy migration."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from uniadmission.core.config import settings

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_MIGRATION_LOCK_ID = 815_001

engine = create_async_engine(
    URL.create(
        "postgresql+psycopg",
        username=settings.postgres_user, password=settings.postgres_password,
        host=settings.postgres_host, port=settings.postgres_port, database=settings.postgres_db,
    ),
    connect_args={"connect_timeout": 10},
    pool_size=10,
    pool_pre_ping=True,
)
_session_factory = async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session() -> AsyncIterator[AsyncSession]:
    """Mỗi khối `async with` là một transaction: commit khi xong, rollback khi lỗi."""
    async with _session_factory.begin() as db:
        yield db


async def run_migrations() -> None:
    """Chạy các file SQL trong migrations/ chưa được áp dụng, theo thứ tự tên file."""
    async with engine.begin() as conn:
        # Khoá để nhiều tiến trình khởi động cùng lúc không chạy trùng
        await conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _MIGRATION_LOCK_ID})
        await conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        ))
        applied = set((await conn.execute(text("SELECT version FROM schema_migrations"))).scalars())
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.stem in applied:
                continue
            await conn.exec_driver_sql(path.read_text(encoding="utf-8"))
            await conn.execute(
                text("INSERT INTO schema_migrations (version) VALUES (:version)"), {"version": path.stem})
            logger.info("Đã áp dụng migration %s", path.stem)
