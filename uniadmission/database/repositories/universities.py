"""Kho tri thức về các trường (pgvector)."""

from sqlalchemy import ColumnElement, Row, and_, delete, exists, func, insert, or_, select, text
from sqlalchemy.orm import aliased

from uniadmission.database.connection import session
from uniadmission.database.models import AdmissionScore, TuitionFee, University, UniversityChunk, UniversitySection
from uniadmission.rag.chunking import passage
from uniadmission.rag.text import search_key


async def list_universities() -> list[University]:
    async with session() as db:
        return list(await db.scalars(select(University).order_by(University.id)))


async def count_universities() -> int:
    async with session() as db:
        return await db.scalar(select(func.count()).select_from(University))


async def get_sections(university_id: int, section: str) -> list[UniversitySection]:
    """Các bản của một mục, mới nhất trước."""
    async with session() as db:
        return list(await db.scalars(
            select(UniversitySection)
            .where(UniversitySection.university_id == university_id, UniversitySection.section == section)
            .order_by(UniversitySection.collected.desc())))


# Điểm từ khoá: tổng độ hiếm (IDF) của các từ trùng, chia cho đoạn cao nhất. Từ có trong nhiều cách diễn đạt được
# tính nhiều lần. Điểm ngữ nghĩa: độ lệch chuẩn hoá của khoảng cách cosine, chia 4 để cùng thang với điểm từ khoá.
# Tỉ lệ 7:3 chọn bằng `make eval-rag`.
SEARCH = text("""
    WITH chunk AS (
        SELECT c.id, s.university_id, c.section_id, c.label, c.content, c.terms,
               1 - (c.embedding <=> CAST(:embedding AS vector)) AS similarity
        FROM university_chunks c JOIN university_sections s ON s.id = c.section_id
             JOIN universities u ON u.id = s.university_id
        WHERE CAST(:topic AS text) = ANY (c.topics)
              AND (cardinality(CAST(:provinces AS text[])) = 0 OR u.provinces && CAST(:provinces AS text[]))
    ), wanted AS (
        SELECT term, count(*) AS weight FROM unnest(CAST(:terms AS text[])) term GROUP BY term
    ), hit AS (
        SELECT chunk.id, term, weight, count(*) OVER (PARTITION BY term) AS df
        FROM chunk CROSS JOIN LATERAL unnest(chunk.terms) term JOIN wanted USING (term)
    ), keyword AS (
        SELECT id, sum(weight * ln(1 + ((SELECT count(*) FROM chunk) - df + 0.5) / (df + 0.5))) AS score
        FROM hit GROUP BY id
    ), scored AS (
        SELECT chunk.*,
               0.7 * coalesce(keyword.score / max(keyword.score) OVER (), 0)
               + 0.3 * coalesce((similarity - avg(similarity) OVER ()) / nullif(stddev(similarity) OVER (), 0), 0) / 4
               AS score
        FROM chunk LEFT JOIN keyword USING (id)
    ), best AS (
        SELECT DISTINCT ON (university_id) * FROM scored ORDER BY university_id, score DESC, id
    )
    SELECT u.id AS university_id, u.name, u.provinces, best.label, best.content, s.year, s.collected
    FROM best JOIN universities u ON u.id = best.university_id JOIN university_sections s ON s.id = best.section_id
    ORDER BY best.score DESC, u.id
    LIMIT :limit
""")


async def search_chunks(
    terms: list[str], embedding: list[float], topic: str, limit: int, provinces: list[str] = [],
) -> list[Row]:
    """Mỗi trường một đoạn khớp nhất, trường khớp nhất trước."""
    async with session() as db:
        return list(await db.execute(
            SEARCH, {"terms": terms, "embedding": str(embedding), "topic": topic, "limit": limit,
                     "provinces": provinces}))


def _mentions(key: ColumnElement[str], names: list[str]) -> ColumnElement[bool]:
    """Khớp từ đầu một từ: "y khoa" không khớp "quản lý khoa học"."""
    return or_(*(func.strpos(" " + key, " " + search_key(name)) > 0 for name in names))


def _taught_in(row: type[AdmissionScore] | type[TuitionFee], provinces: list[str]) -> ColumnElement[bool]:
    """Ngành dạy ở cơ sở khác thì xét theo nơi của cơ sở đó, không theo nơi của trường."""
    return or_(row.province.in_(provinces), and_(row.province == "", University.provinces.overlap(provinces)))


async def find_scores(
    year: int | None, method: str, majors: list[str] = [], subjects: str = "",
    university_ids: list[int] | None = None, min_score: float | None = None, max_score: float | None = None,
    provinces: list[str] = [],
) -> list[tuple[University, AdmissionScore]]:
    """Các cặp (trường, điểm chuẩn), năm mới và điểm cao trước. `year` trống: năm mới nhất của từng trường."""
    query = (
        select(University, AdmissionScore)
        .join(University, University.id == AdmissionScore.university_id)
        .where(AdmissionScore.method == method)
        .order_by(AdmissionScore.year.desc(), AdmissionScore.score.desc(), University.name, AdmissionScore.major)
    )
    if year is None:
        other = aliased(AdmissionScore)
        year = select(func.max(other.year)).where(
            other.university_id == AdmissionScore.university_id, other.method == method).scalar_subquery()
    query = query.where(AdmissionScore.year == year)
    if majors:
        query = query.where(_mentions(AdmissionScore.major_key, majors))
    if subjects:
        # Dòng không ghi tổ hợp thì giữ lại, để không bỏ sót ngành
        query = query.where(or_(
            AdmissionScore.subjects == "", func.strpos(AdmissionScore.subjects, subjects.strip().upper()) > 0))
    if university_ids is not None:
        query = query.where(AdmissionScore.university_id.in_(university_ids))
    if provinces:
        query = query.where(_taught_in(AdmissionScore, provinces))
    if min_score is not None:
        query = query.where(AdmissionScore.score >= min_score)
    if max_score is not None:
        query = query.where(AdmissionScore.score <= max_score)
    async with session() as db:
        return [tuple(row) for row in await db.execute(query)]


async def find_tuition(
    school_year: int, majors: list[str] = [], university_ids: list[int] | None = None,
    min_per_year: int | None = None, max_per_year: int | None = None, provinces: list[str] = [],
) -> list[tuple[University, TuitionFee]]:
    """Các cặp (trường, học phí), rẻ trước. Mỗi chương trình lấy mức mới nhất tính đến `school_year`."""
    newer, named = aliased(TuitionFee), aliased(TuitionFee)
    query = (
        select(University, TuitionFee)
        .join(University, University.id == TuitionFee.university_id)
        .where(or_(TuitionFee.year.is_(None), TuitionFee.year <= school_year))
        .where(~exists().where(
            newer.university_id == TuitionFee.university_id, newer.program == TuitionFee.program,
            newer.year > TuitionFee.year, newer.year <= school_year))
        .order_by(TuitionFee.min_per_year, TuitionFee.max_per_year, University.name, TuitionFee.program)
    )
    if majors:
        # Trường không kể tên ngành này trong bảng học phí thì lấy mức chung, miễn là trường có đào tạo ngành đó
        query = query.where(or_(_mentions(TuitionFee.program_key, majors), and_(
            TuitionFee.broad,
            ~exists().where(named.university_id == TuitionFee.university_id, _mentions(named.program_key, majors)),
            exists().where(
                AdmissionScore.university_id == TuitionFee.university_id, _mentions(AdmissionScore.major_key, majors)))))
    if university_ids is not None:
        query = query.where(TuitionFee.university_id.in_(university_ids))
    if provinces:
        query = query.where(_taught_in(TuitionFee, provinces))
    if min_per_year is not None:
        query = query.where(TuitionFee.max_per_year >= min_per_year)
    if max_per_year is not None:
        query = query.where(TuitionFee.min_per_year <= max_per_year)
    async with session() as db:
        return [tuple(row) for row in await db.execute(query)]


async def get_embeddings() -> dict[str, list[float]]:
    """Embedding đang có, theo văn bản đã dùng để tính. Đổi model embedding thì phải xoá bảng university_chunks."""
    query = (
        select(University.name, UniversityChunk.label, UniversityChunk.content, UniversityChunk.embedding)
        .join(UniversitySection, UniversitySection.id == UniversityChunk.section_id)
        .join(University, University.id == UniversitySection.university_id))
    async with session() as db:
        return {passage(name, label, content): vector for name, label, content, vector in await db.execute(query)}


async def replace_all(
    universities: list[dict], sections: list[dict], scores: list[dict], tuition: list[dict], chunks: list[dict],
) -> None:
    """Thay toàn bộ kho tri thức trong một transaction, người dùng không thấy trạng thái dở dang."""
    async with session() as db:
        await db.execute(delete(University))
        await db.execute(insert(University), universities)
        await db.execute(insert(UniversitySection), sections)
        await db.execute(insert(AdmissionScore), scores)
        await db.execute(insert(TuitionFee), tuition)
        await db.execute(insert(UniversityChunk), chunks)
