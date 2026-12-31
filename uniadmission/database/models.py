"""Ánh xạ ORM. Cấu trúc bảng do migrations/*.sql quyết định."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, Numeric, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 384


class Base(DeclarativeBase):
    type_annotation_map = {
        str: Text,
        datetime: TIMESTAMP(timezone=True),
        list[str]: ARRAY(Text),
        list[dict[str, Any]]: JSONB,
        dict[str, Any]: JSONB,
    }


def _uuid_key() -> Mapped[str]:
    return mapped_column(UUID(as_uuid=False), primary_key=True, server_default=func.gen_random_uuid())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = _uuid_key()
    role: Mapped[str] = mapped_column(server_default="user")  # Không còn dùng, giữ để chuyển được dữ liệu cũ
    username: Mapped[str]
    email: Mapped[str]
    password_hash: Mapped[str]
    full_name: Mapped[str]
    token_version: Mapped[int] = mapped_column(default=0)


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[str] = _uuid_key()
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[str] = _uuid_key()
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id"))
    role: Mapped[str]
    text: Mapped[str]
    model_id: Mapped[str]
    sources: Mapped[list[dict[str, Any]]] = mapped_column(default=list)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(default=list)
    usage: Mapped[dict[str, Any]] = mapped_column(default=dict)  # Số token theo agent, xem core.types.Usage
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    @property
    def ended(self) -> str:
        return self.params.get("ended", "")


class ModelServer(Base):
    __tablename__ = "model_servers"

    id: Mapped[str] = _uuid_key()
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    url: Mapped[str]
    api_key: Mapped[str]
    models: Mapped[list[dict[str, Any]]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class University(Base):
    __tablename__ = "universities"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str]
    acronym: Mapped[str]
    name: Mapped[str]
    aliases: Mapped[list[str]]
    provinces: Mapped[list[str]] = mapped_column(default=list)


class UniversitySection(Base):
    __tablename__ = "university_sections"

    id: Mapped[int] = mapped_column(primary_key=True)
    university_id: Mapped[int] = mapped_column(ForeignKey("universities.id"))
    section: Mapped[str]
    content: Mapped[str]
    collected: Mapped[date]
    year: Mapped[int | None]
    url: Mapped[str]


class AdmissionScore(Base):
    __tablename__ = "admission_scores"

    id: Mapped[int] = mapped_column(primary_key=True)
    university_id: Mapped[int] = mapped_column(ForeignKey("universities.id"))
    major: Mapped[str]
    major_key: Mapped[str]
    subjects: Mapped[str]
    method: Mapped[str]
    year: Mapped[int]
    score: Mapped[float]
    note: Mapped[str]
    province: Mapped[str] = mapped_column(default="")  # Nơi học của riêng ngành này, trống là ở nơi của trường


class TuitionFee(Base):
    __tablename__ = "tuition_fees"

    id: Mapped[int] = mapped_column(primary_key=True)
    university_id: Mapped[int] = mapped_column(ForeignKey("universities.id"))
    program: Mapped[str]
    program_key: Mapped[str]
    broad: Mapped[bool]
    unit: Mapped[str]
    min_fee: Mapped[int]
    max_fee: Mapped[int]
    year: Mapped[int | None]
    min_per_year: Mapped[int]
    max_per_year: Mapped[int]
    estimated: Mapped[bool]
    note: Mapped[str]
    province: Mapped[str] = mapped_column(default="")  # Nơi học của riêng ngành này, trống là ở nơi của trường


class UniversityChunk(Base):
    __tablename__ = "university_chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    section_id: Mapped[int] = mapped_column(ForeignKey("university_sections.id"))
    topics: Mapped[list[str]]
    label: Mapped[str]
    content: Mapped[str]
    terms: Mapped[list[str]]
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM))


class PdfText(Base):
    __tablename__ = "pdf_texts"

    sha256: Mapped[str] = mapped_column(primary_key=True)
    content: Mapped[str]
    total_pages: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
