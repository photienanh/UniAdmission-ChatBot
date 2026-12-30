"""Ứng dụng FastAPI. Chạy: `make run` hoặc `uvicorn uniadmission.api.main:app`."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from uniadmission.api.deps import NO_CACHE, RenewToken
from uniadmission.api.routes import auth, chat, model_servers, pages
from uniadmission.core.config import PACKAGE_DIR, settings
from uniadmission.database.connection import engine, run_migrations
from uniadmission.database.repositories.universities import count_universities
from uniadmission.llm import embeddings
from uniadmission.llm.providers import available_providers
from uniadmission.services import model_servers as server_connections

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
for name in ("httpx", "httpx2"):
    logging.getLogger(name).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


class AppStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if settings.is_development:
            response.headers.update(NO_CACHE)
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    await run_migrations()
    if not await count_universities():
        logger.warning("Kho tri thức đang trống. Chạy `make import` để nạp dữ liệu các trường.")
    if not available_providers():
        logger.warning("Chưa có API key LLM trong .env, chỉ dùng được model trên máy chủ mà người dùng tự kết nối.")
    warm_up = asyncio.create_task(embeddings.warm_up())  # chạy nền, web mở được ngay
    yield
    warm_up.cancel()
    await server_connections.close()
    await engine.dispose()


app = FastAPI(
    title="UniAdmission", lifespan=lifespan,
    # Không có openapi.json thì /docs và /redoc cũng tắt theo
    openapi_url="/openapi.json" if settings.is_development else None,
)
app.add_middleware(RenewToken)
app.mount("/static", AppStaticFiles(directory=PACKAGE_DIR / "web" / "static"), name="static")
for module in (pages, auth, chat, model_servers):
    app.include_router(module.router)
