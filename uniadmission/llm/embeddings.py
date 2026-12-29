"""Embedding chạy trên máy bằng multilingual-e5-small.

Model e5 yêu cầu tiền tố "query: " cho câu hỏi và "passage: " cho tài liệu. Đổi model thì xoá bảng university_chunks
rồi chạy `make import`, vì lần nạp sau dùng lại vector đã có.
"""

import asyncio
import threading
from typing import Iterable

MODEL_NAME = "intfloat/multilingual-e5-small"

_model = None
_lock = threading.Lock()


def _encode(texts: list[str]) -> list[list[float]]:
    global _model
    with _lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer  # kéo theo torch, chỉ nạp khi cần
            _model = SentenceTransformer(MODEL_NAME, device="cpu")
        return _model.encode(texts, normalize_embeddings=True, batch_size=32).tolist()


async def embed_queries(texts: Iterable[str]) -> list[list[float]]:
    return await asyncio.to_thread(_encode, [f"query: {text}" for text in texts])


async def embed_passages(texts: Iterable[str]) -> list[list[float]]:
    return await asyncio.to_thread(_encode, [f"passage: {text}" for text in texts])
