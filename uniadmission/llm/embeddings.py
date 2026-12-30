"""Embedding chạy trên máy bằng multilingual-e5-small.

Model e5 yêu cầu tiền tố "query: " cho câu hỏi và "passage: " cho tài liệu. Đổi model thì xoá bảng university_chunks
rồi chạy `make import`, vì lần nạp sau dùng lại vector đã có.
"""

import asyncio
import logging
import threading
from typing import Iterable

MODEL_NAME = "intfloat/multilingual-e5-small"

logger = logging.getLogger(__name__)

_model = None
_lock = threading.Lock()


def _encode(texts: list[str]) -> list[list[float]]:
    global _model
    with _lock:
        if _model is None:
            from sentence_transformers import SentenceTransformer  # kéo theo torch, import ở đây để không chặn lúc khởi động
            _model = SentenceTransformer(MODEL_NAME, device="cpu")
        return _model.encode(texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False).tolist()


async def warm_up() -> None:
    """Nạp model sẵn để câu hỏi đầu tiên không phải chờ. Lỗi thì chỉ ghi log, lần tìm kiếm sau sẽ thử nạp lại."""
    try:
        await embed_queries(["khởi động"])
        logger.info("Model embedding đã sẵn sàng.")
    except Exception:
        logger.exception("Chưa nạp được model embedding")


async def embed_queries(texts: Iterable[str]) -> list[list[float]]:
    return await asyncio.to_thread(_encode, [f"query: {text}" for text in texts])


async def embed_passages(texts: Iterable[str]) -> list[list[float]]:
    return await asyncio.to_thread(_encode, [f"passage: {text}" for text in texts])
