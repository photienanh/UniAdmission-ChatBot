"""Dữ liệu vào và ra của API."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field

from uniadmission.core.types import Ending, ModelInfo, Source, Step


def _storable(text: str) -> str:
    if "\0" in text:
        raise ValueError("Không được chứa ký tự NUL")  # PostgreSQL không lưu được
    return text


Text = Annotated[str, AfterValidator(_storable)]


class LoginRequest(BaseModel):
    username: Text = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(LoginRequest):
    password: str = Field(min_length=8, max_length=256)  # Tài khoản cũ có mật khẩu ngắn hơn vẫn đăng nhập được
    full_name: Text = Field(min_length=1, max_length=1024)
    email: EmailStr


class DeleteAccountRequest(BaseModel):
    confirm: str = Field(max_length=100)
    password: str = Field(min_length=1, max_length=256)


class ChatRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    text: Text = Field(min_length=1, max_length=20_000)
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
    url: Text = Field(min_length=1, max_length=500)
    api_key: str = Field("", max_length=500)


class ModelServerOut(BaseModel):
    """Không bao giờ trả API key về trình duyệt."""

    id: str
    url: str
    name: str
    online: bool
    error: str | None
    models: list[ModelInfo]
