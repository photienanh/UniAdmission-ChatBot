"""Mật khẩu và JWT."""

import time
from dataclasses import dataclass
from uuid import UUID

import jwt
from werkzeug.security import check_password_hash, generate_password_hash

from uniadmission.core.config import settings

hash_password = generate_password_hash
verify_password = check_password_hash


@dataclass(frozen=True)
class Token:
    user_id: str
    version: int  # Khác `users.token_version` là đã bị thu hồi
    expires: float

    @property
    def should_renew(self) -> bool:
        """Đã dùng quá nửa thời hạn. Người còn đang dùng thì được gia hạn, không bị đăng xuất giữa chừng."""
        return self.expires - time.time() < settings.jwt_duration / 2


def create_token(user_id: str, version: int) -> str:
    # Dùng ID thay vì username: xoá tài khoản rồi thì username có thể thuộc về người khác
    return jwt.encode(
        {"sub": user_id, "ver": version, "exp": int(time.time()) + settings.jwt_duration},
        settings.jwt_secret_key, algorithm=settings.jwt_algorithm,
    )


def read_token(token: str) -> Token | None:
    """None nếu token sai, hết hạn hoặc theo dạng cũ."""
    try:
        data = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm],
                          options={"require": ["sub", "ver", "exp"]})
        return Token(str(UUID(data["sub"])), data["ver"], data["exp"])
    except (jwt.PyJWTError, ValueError):
        return None
