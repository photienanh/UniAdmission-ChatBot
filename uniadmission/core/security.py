"""Mật khẩu và JWT."""

from datetime import datetime, timedelta, timezone

import jwt
from werkzeug.security import check_password_hash, generate_password_hash

from uniadmission.core.config import settings

hash_password = generate_password_hash
verify_password = check_password_hash


def create_token(username: str) -> str:
    expires = datetime.now(timezone.utc) + timedelta(seconds=settings.jwt_duration)
    return jwt.encode(
        {"sub": username, "exp": expires},
        settings.jwt_secret_key, algorithm=settings.jwt_algorithm,
    )


def read_username(token: str) -> str | None:
    """Trả về username, hoặc None nếu token sai hoặc hết hạn."""
    try:
        return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm]).get("sub")
    except jwt.PyJWTError:
        return None
