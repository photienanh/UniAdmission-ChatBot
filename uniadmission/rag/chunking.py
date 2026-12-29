"""Cắt một trường thông tin thành các đoạn nhỏ, mỗi đoạn một ý."""

from uniadmission.rag.text import TABLE_RULE

CHUNK_CHARS = 600


def passage(school: str, label: str, content: str) -> str:
    """Văn bản dùng để tính embedding của một đoạn."""
    return f"{label} – {school}\n{content}"


def split_chunks(content: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Cắt theo dòng; đoạn nằm giữa bảng được lặp lại tiêu đề bảng, dòng quá dài thì cắt theo câu."""
    lines = [part for line in content.splitlines() if line.strip() for part in _split_line(line.strip(), limit)]
    chunks: list[str] = []
    current: list[str] = []
    header: list[str] = []
    for i, line in enumerate(lines):
        next_line = lines[i + 1] if i + 1 < len(lines) else ""
        if TABLE_RULE.fullmatch(next_line) and "|" in next_line:
            header = [line]
        elif "|" not in line:
            header = []
        if TABLE_RULE.fullmatch(line):
            continue
        if current and sum(map(len, current)) + len(line) > limit:
            chunks.append("\n".join(current))
            current = [] if line in header else list(header)
        current.append(line)
    if current:
        chunks.append("\n".join(current))
    return chunks


def _split_line(line: str, limit: int) -> list[str]:
    if len(line) <= limit or "|" in line:
        return [line]
    parts = [""]
    for sentence in line.replace(". ", ".\0").replace("; ", ";\0").split("\0"):
        if parts[-1] and len(parts[-1]) + len(sentence) > limit:
            parts.append("")
        parts[-1] = f"{parts[-1]} {sentence}".strip()
    return parts
