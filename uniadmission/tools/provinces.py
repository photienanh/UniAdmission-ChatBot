"""Tên tỉnh, thành phố hiện nay (từ 07/2025) và các tỉnh cũ đã sáp nhập vào."""

from uniadmission.rag.text import search_key

HCMC = "TP. Hồ Chí Minh"
MERGED: dict[str, tuple[str, ...]] = {
    "Hà Nội": (), "Huế": ("Thừa Thiên Huế",), "Lai Châu": (), "Điện Biên": (), "Sơn La": (), "Lạng Sơn": (),
    "Quảng Ninh": (), "Thanh Hóa": (), "Nghệ An": (), "Hà Tĩnh": (), "Cao Bằng": (),
    "Tuyên Quang": ("Hà Giang",), "Lào Cai": ("Yên Bái",), "Thái Nguyên": ("Bắc Kạn",),
    "Phú Thọ": ("Vĩnh Phúc", "Hòa Bình"), "Bắc Ninh": ("Bắc Giang",), "Hưng Yên": ("Thái Bình",),
    "Hải Phòng": ("Hải Dương",), "Ninh Bình": ("Hà Nam", "Nam Định"), "Quảng Trị": ("Quảng Bình",),
    "Đà Nẵng": ("Quảng Nam",), "Quảng Ngãi": ("Kon Tum",), "Gia Lai": ("Bình Định",), "Khánh Hòa": ("Ninh Thuận",),
    "Lâm Đồng": ("Đắk Nông", "Bình Thuận"), "Đắk Lắk": ("Phú Yên",),
    HCMC: ("Hồ Chí Minh", "HCM", "TP HCM", "TPHCM", "Sài Gòn", "Bình Dương", "Bà Rịa - Vũng Tàu", "Vũng Tàu"),
    "Đồng Nai": ("Bình Phước",), "Tây Ninh": ("Long An",), "Cần Thơ": ("Sóc Trăng", "Hậu Giang"),
    "Vĩnh Long": ("Bến Tre", "Trà Vinh"), "Đồng Tháp": ("Tiền Giang",), "Cà Mau": ("Bạc Liêu",),
    "An Giang": ("Kiên Giang",),
}
_CURRENT = {search_key(name): current for current, old in MERGED.items() for name in (current, *old)}

# Tên dài trước, để ghép vào biểu thức chính quy
PROVINCE_KEYS = sorted(_CURRENT, key=len, reverse=True)


def current_province(name: str) -> str | None:
    """Tên hiện nay của một tỉnh, thành phố viết theo cách bất kỳ; None nếu không nhận ra."""
    key = search_key(name)
    for prefix in ("thanh pho ", "tinh "):
        key = key.removeprefix(prefix)
    return _CURRENT.get(key)
