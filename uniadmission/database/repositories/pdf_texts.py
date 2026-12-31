"""Chữ đã nhận dạng từ các file PDF scan."""

from sqlalchemy.dialects.postgresql import insert

from uniadmission.database.connection import session
from uniadmission.database.models import PdfText


async def get(sha256: str) -> PdfText | None:
    async with session() as db:
        return await db.get(PdfText, sha256)


async def save(sha256: str, content: str, total_pages: int) -> None:
    async with session() as db:
        await db.execute(insert(PdfText).values(
            sha256=sha256, content=content.replace("\0", ""), total_pages=total_pages).on_conflict_do_nothing())
