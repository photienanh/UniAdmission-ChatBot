"""Tìm kiếm lai trên mọi trường: từ khoá và ngữ nghĩa, mỗi trường một kết quả."""

from sqlalchemy import Row

from uniadmission.database.repositories import universities as repo
from uniadmission.llm import embeddings
from uniadmission.rag.text import terms


async def search(queries: list[str], topic: str, limit: int, provinces: list[str] = []) -> list[Row]:
    """`queries` là các cách diễn đạt khác nhau của cùng một ý; đoạn khớp nhiều cách được xếp cao hơn."""
    vectors = await embeddings.embed_queries(queries)
    mean = [sum(values) / len(vectors) for values in zip(*vectors)]
    return await repo.search_chunks([t for q in queries for t in terms(q)], mean, topic, limit, provinces)
