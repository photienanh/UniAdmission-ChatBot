"""Nhận ra trường đại học được nhắc tới trong một đoạn văn bản."""

import re
import unicodedata
from functools import lru_cache
from typing import Iterable

from uniadmission.database.models import University
from uniadmission.tools.provinces import PROVINCE_KEYS, current_province

_ABBREVIATIONS = {
    "đhqghn": "đại học quốc gia hà nội", "đhqghcm": "đại học quốc gia hồ chí minh", "đhqg": "đại học quốc gia",
    "đh": "đại học", "hv": "học viện", "cđ": "cao đẳng", "hn": "hà nội",
}
_HCMC = re.compile(r"\b(?:thành phố|thanh pho|tp)[\s.]*(?:hồ chí minh|ho chi minh|hcm)\b|\bhcm\b")
# Phần chỉ nơi học ở cuối tên: "Đại học Luật TP.HCM", "Đại học Luật Huế" đều hay được gọi là "Đại học Luật"
_PLACE = re.compile(r"(?: đại học| đại học quốc gia)? (?:hà nội|hồ chí minh|huế|đà nẵng|thái nguyên|cần thơ|hải phòng)$")
_NEXT_PROVINCE = re.compile(rf" (?:dai hoc (?:quoc gia )?)?({'|'.join(PROVINCE_KEYS)})\b")


@lru_cache(maxsize=8192)
def _plain_name(name: str) -> str:
    return _strip_accents(name)


def _strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


def normalize(text: str) -> str:
    """Chữ thường, bỏ dấu câu, viết đủ các từ viết tắt; giữ dấu tiếng Việt."""
    text = _HCMC.sub("hồ chí minh", unicodedata.normalize("NFC", text).lower())
    words = re.findall(r"\w+", text)
    # "trường" có hay không cũng là cùng một tên
    return " ".join(_ABBREVIATIONS.get(w, w) for w in words if w != "trường")


def school_names(school: University) -> set[str]:
    """Mọi cách gọi một trường, đã chuẩn hoá."""
    return set(_names(school.name, school.acronym, tuple(school.aliases)))


@lru_cache(maxsize=4096)  # Tính lại cho mọi trường ở mỗi lần dò thì mất vài chục ms
def _names(name: str, acronym: str, aliases: tuple[str, ...]) -> frozenset[str]:
    without_note = re.sub(r"\(.*?\)", "", name)
    names = {name, without_note, acronym, acronym.replace("VNU - ", ""), *aliases}
    names = {normalize(name) for name in names} - {""}
    short = (_PLACE.sub("", name) for name in names)
    return frozenset(names | {name for name in short if len(name.split()) > 2 and name != "đại học quốc gia"})


def _positions(name: str, text: str, plain_text: str) -> Iterable[int]:
    # Tên một từ phải khớp cả dấu: "HAU" không phải là "hậu". Tên dài thì chấp nhận gõ không dấu.
    if " " in name:
        name, text = _plain_name(name), plain_text
    if name not in text:  # Nhanh hơn regex nhiều, mà hầu hết các tên đều không có
        return ()
    return (m.start() for m in re.finditer(rf"\b{re.escape(name)}\b", text))


def find_schools(text: str, schools: Iterable[University]) -> list[University]:
    """Các trường được nhắc tới trong `text`, theo thứ tự xuất hiện.

    Tên dài được ưu tiên: "Đại học Công nghệ Giao thông vận tải" không phải là "Đại học Công nghệ". Nhiều trường trùng
    tên thì chọn trường ở tỉnh viết ngay sau tên, không ghi tỉnh thì giữ cả.
    """
    text = normalize(text)
    plain = _strip_accents(text)
    matches = [
        (start, start + len(name), school)
        for school in schools for name in school_names(school)
        for start in _positions(name, text, plain)
    ]
    for start, end in {m[:2] for m in matches}:
        if following := _NEXT_PROVINCE.match(plain, end):
            province = current_province(following[1])
            same = [m for m in matches if m[:2] == (start, end)]
            if any(province in m[2].provinces for m in same):
                matches = [m for m in matches if m[:2] != (start, end) or province in m[2].provinces]
    matches.sort(key=lambda m: m[0] - m[1])
    kept: list[tuple[int, int, University]] = []
    for start, end, school in matches:
        same_place = [k for k in kept if start < k[1] and k[0] < end]
        # Các trường trùng tên (ví dụ ULSA có hai cơ sở) thì giữ cả
        if all(k[:2] == (start, end) for k in same_place) and school not in [k[2] for k in kept]:
            kept.append((start, end, school))
    return [school for _, _, school in sorted(kept, key=lambda m: m[0])]


def resolve_school(name: str, schools: list[University]) -> list[University]:
    """Tìm trường từ tên, tên viết tắt hoặc mã tuyển sinh mà agent đưa ra."""
    by_code = [s for s in schools if s.code and s.code.lower() == name.strip().lower()]
    return find_schools(name, schools) or by_code
