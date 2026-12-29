"""Dữ liệu vào và ra của API."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from uniadmission.core.types import Ending, ModelInfo, Source, Step


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(LoginRequest):
    full_name: str = Field(min_length=1, max_length=1024)
    email: EmailStr


class DeleteAccountRequest(BaseModel):
    confirm: str = Field(max_length=100)
    password: str = Field(min_length=1, max_length=256)


class ChatRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    text: str = Field(min_length=1, max_length=20_000)
    model_id: str
    session_id: UUID | None = None


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: str
    role: str
    text: str
    model_id: str
    sources: list[Source]
    steps: list[Step]
    ended: Ending
    created_at: datetime


class SessionMessages(BaseModel):
    session: SessionOut
    messages: list[MessageOut]


class ModelServerRequest(BaseModel):
    url: str = Field(min_length=1, max_length=500)
    api_key: str = Field("", max_length=500)


class ModelServerOut(BaseModel):
    """Không bao giờ trả API key về trình duyệt."""

    id: str
    url: str
    name: str
    online: bool
    error: str | None
    models: list[ModelInfo]
