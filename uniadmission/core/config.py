"""Cấu hình đọc từ biến môi trường và file .env ở thư mục gốc của dự án."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]
PACKAGE_DIR = ROOT_DIR / "uniadmission"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_DIR / ".env", extra="ignore")

    # Đăng nhập
    jwt_secret_key: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    jwt_duration: int = 7 * 24 * 3600  # Giây không dùng tới thì phải đăng nhập lại; còn dùng thì được gia hạn

    # LLM: provider chính, các provider còn lại có key sẽ là dự phòng
    llm_provider: str = "openai"
    openai_api_key: str = ""
    openrouter_api_key: str = ""
    deepseek_api_key: str = ""

    # Để trống: agent không tìm được trên web
    brave_api_key: str = ""

    postgres_host: str = "localhost"
    postgres_port: int = 5433
    postgres_db: str = "uniadmission"
    postgres_user: str = "uniadmission"
    postgres_password: str = Field(min_length=1)

    is_development: bool = False
    # Cho người dùng kết nối máy chủ mô hình ở localhost, mạng LAN. Chỉ bật khi tự chạy trên máy mình:
    # trên server công khai, ai có tài khoản cũng sẽ gọi được vào mạng nội bộ của server
    allow_private_model_servers: bool = False


settings = Settings()
