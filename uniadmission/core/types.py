"""Kiểu dữ liệu dùng chung giữa các tầng."""

from typing import Literal, TypedDict

from pydantic import BaseModel, Field


# Vì sao câu trả lời dừng sớm: chạm giới hạn độ dài, hoặc người dùng bấm dừng hay đóng trang; "" là đã xong
Ending = Literal["", "length", "stopped"]


class Source(TypedDict):
    """Một tài liệu tham khảo mà tool tìm được."""

    url: str
    title: str
    description: str
    text: str


class Step(TypedDict):
    """Một việc agent đã làm, hiển thị cho người dùng."""

    id: int
    agent: str
    label: str
    status: str  # "running", "done" hoặc "error"


class Usage(TypedDict):
    """Số token một agent đã dùng để trả lời một câu hỏi."""

    calls: int  # Số lượt gọi LLM
    measured: int  # Số lượt có báo số token; lượt bị dừng giữa chừng thì không có
    input: int  # Gồm cả phần cache
    cached: int
    output: int
    cost: float | None  # USD, None nếu không rõ giá


class ModelInfo(TypedDict):
    """Một model gọi bằng API key trong .env."""

    id: str
    name: str


class GenerationParams(BaseModel):
    """Tham số sinh chữ của một agent."""

    temperature: float = Field(0.5, ge=0, le=2)
    top_p: float = Field(0.9, gt=0, le=1)
    max_tokens: int = Field(2048, ge=1, le=8192)
