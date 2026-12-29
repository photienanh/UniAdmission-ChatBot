"""Kết nối tới máy chủ mô hình do người dùng tự chạy: vLLM trên Kaggle hoặc Colab, Ollama, llama.cpp, LM Studio...

Ứng dụng luôn là bên gọi đi. Máy chủ chỉ cần có API kiểu OpenAI:

- `GET  {url}/models`            danh sách model, cũng dùng để kiểm tra còn sống. Nên kèm `max_model_len`.
- `POST {url}/chat/completions`  stream và gọi tool (`tools`, `tool_choice`).
- `Authorization: Bearer <key>`  nếu máy chủ có đặt key.
"""

import asyncio
import ipaddress
import json
import logging
import socket
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from openai import APIConnectionError, APIStatusError

from uniadmission.core.config import settings
from uniadmission.database.models import ModelServer
from uniadmission.database.repositories import model_servers as repo
from uniadmission.llm.providers import ServerProvider

logger = logging.getLogger(__name__)

MAX_SERVERS = 10  # Mỗi người dùng
MAX_MODELS = 50  # Mỗi máy chủ
MAX_LIST_BYTES = 1_000_000
PING_TIMEOUT = 6
# Các tab và lượt chat dùng chung một lần ping. ngrok miễn phí chỉ cho 20.000 request mỗi tháng.
PING_TTL = 10

DEFAULT_CONTEXT = 16_384  # Khi máy chủ không cho biết
MIN_CONTEXT = 8_192  # Riêng prompt và mô tả tool đã khoảng 3.000 token

_ENDPOINTS = ("/chat/completions", "/completions", "/models")


class ServerError(Exception):
    """Không dùng được máy chủ; nội dung hiện cho người dùng."""


# --- Địa chỉ và kết nối ---

def normalize_url(raw: str) -> str:
    """Nhận cả `https://host`, `https://host/v1` lẫn địa chỉ đầy đủ của một endpoint."""
    raw = raw.strip()
    try:
        parts = urlsplit(raw if "://" in raw else f"https://{raw}")
        host, port = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host or parts.scheme not in ("http", "https") or parts.username or parts.password:
        raise ServerError("Địa chỉ không hợp lệ. Ví dụ: https://ten-cua-ban.ngrok-free.app/v1")
    path = parts.path.rstrip("/")
    path = next((path.removesuffix(e) for e in _ENDPOINTS if path.endswith(e)), path)
    host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host}{f':{port}' if port else ''}{path or '/v1'}"


class _BlockedAddress(httpx.ConnectError):
    pass


def _is_allowed(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    # 169.254.169.254 là nơi máy ảo trên cloud để lộ thông tin đăng nhập, nên không bao giờ được gọi
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return ip.is_global or settings.allow_private_model_servers


class _GuardedTransport(httpx.AsyncHTTPTransport):
    """Người dùng tự nhập địa chỉ, nên phải chặn việc mượn server này để gọi vào mạng nội bộ của nó.

    Nối thẳng tới IP vừa kiểm tra, để tên miền không kịp trỏ sang IP khác sau khi kiểm tra.
    """

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        try:
            found = await asyncio.get_running_loop().getaddrinfo(
                host, request.url.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpx.ConnectError(f"Không tìm thấy {host}", request=request) from exc
        error: httpx.TransportError = _BlockedAddress("Địa chỉ nội bộ", request=request)
        request.extensions = {**request.extensions, "sni_hostname": host}
        # localhost thường có cả ::1 lẫn 127.0.0.1 mà máy chủ chỉ mở một, nên thử lần lượt
        for address in dict.fromkeys(a[4][0] for a in found if _is_allowed(a[4][0])):
            request.url = request.url.copy_with(host=address)  # Header Host vẫn là tên miền ban đầu
            try:
                return await super().handle_async_request(request)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                error = exc
        raise error


_client: httpx.AsyncClient | None = None


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        # Không theo chuyển hướng và không qua proxy: cả hai đều đi vòng được qua bước kiểm tra địa chỉ
        _client = httpx.AsyncClient(
            transport=_GuardedTransport(), trust_env=False, follow_redirects=False,
            headers={"ngrok-skip-browser-warning": "1"})
    return _client


async def close() -> None:
    if _client is not None:
        await _client.aclose()


# --- Kiểm tra máy chủ ---

async def fetch_models(url: str, api_key: str) -> list[dict]:
    """Gọi `GET {url}/models`; ném ServerError nếu máy chủ không đáp ứng quy chuẩn."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    body = b""
    try:
        async with asyncio.timeout(PING_TIMEOUT):
            async with _http().stream("GET", f"{url}/models", headers=headers, timeout=PING_TIMEOUT) as response:
                async for part in response.aiter_bytes():
                    body += part
                    if len(body) > MAX_LIST_BYTES:
                        raise ServerError("Danh sách model của máy chủ quá lớn")
    except _BlockedAddress:
        raise ServerError(
            "Không được kết nối tới địa chỉ nội bộ. Nếu tự chạy ứng dụng trên máy mình, "
            "đặt ALLOW_PRIVATE_MODEL_SERVERS=true trong .env")
    except (httpx.HTTPError, TimeoutError) as exc:
        logger.info("Không gọi được %s: %r", url, exc)
        raise ServerError("Không kết nối được, máy chủ có thể đã tắt")

    if "ngrok-error-code" in response.headers:
        raise ServerError("Đường hầm ngrok không hoạt động, notebook có thể đã dừng")
    if response.status_code in (401, 403):
        raise ServerError("API key không đúng" if api_key else "Máy chủ yêu cầu API key")
    if response.status_code != 200:
        raise ServerError(f"Máy chủ trả về lỗi HTTP {response.status_code} khi lấy danh sách model")
    try:
        return _read_models(json.loads(body))
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ServerError("Đây không phải API kiểu OpenAI: không đọc được danh sách model")


def _read_models(data: dict) -> list[dict]:
    models = []
    for item in data["data"][:MAX_MODELS]:
        # vLLM và SGLang ghi max_model_len, llama.cpp ghi meta.n_ctx, nơi khác không ghi
        name, context = item["id"], item.get("max_model_len") or (item.get("meta") or {}).get("n_ctx")
        if not isinstance(name, str) or not 0 < len(name) <= 200:
            raise ValueError(name)
        models.append({"name": name, "context": context if isinstance(context, int) else DEFAULT_CONTEXT})
    if not models:
        raise ServerError("Máy chủ chưa có model nào")
    usable = [m for m in models if m["context"] >= MIN_CONTEXT]
    if not usable:
        raise ServerError(f"Context của model quá ngắn, cần ít nhất {MIN_CONTEXT} token")
    return usable


@dataclass
class _Status:
    error: str | None
    checked_at: float


_statuses: dict[str, _Status] = {}
_checking: dict[str, asyncio.Task[_Status]] = {}


async def _status(server: ModelServer) -> _Status:
    """Trạng thái không cũ quá PING_TTL; nhiều nơi hỏi cùng lúc thì chỉ ping một lần."""
    known = _statuses.get(server.id)
    if known and time.monotonic() - known.checked_at < PING_TTL:
        return known
    task = _checking.get(server.id)
    if task is None:
        task = _checking[server.id] = asyncio.create_task(_check(server))
        task.add_done_callback(lambda _: _checking.pop(server.id, None))
    return await asyncio.shield(task)


async def _check(server: ModelServer) -> _Status:
    try:
        models, error = await fetch_models(server.url, server.api_key), None
        if models != server.models:
            server.models = models
            await repo.update_models(server.id, models)
    except ServerError as exc:
        error = str(exc)
    status = _statuses[server.id] = _Status(error, time.monotonic())
    return status


# --- Dùng trong API và chat ---

def _view(server: ModelServer, status: _Status) -> dict:
    return {
        "id": server.id, "url": server.url, "name": urlsplit(server.url).netloc,
        "online": status.error is None, "error": status.error,
        "models": [{"id": _provider(server, m).model_id, "name": m["name"]} for m in server.models],
    }


def _provider(server: ModelServer, model: dict) -> ServerProvider:
    return ServerProvider(
        id=f"server:{server.id}", label=model["name"], model=model["name"], base_url=server.url,
        key=server.api_key, context=model["context"],
        chat_kwargs={
            "use_responses_api": False, "http_async_client": _http(),
            # Tắt suy nghĩ để trả lời ngay: vLLM, llama.cpp đọc trường đầu, Ollama đọc trường sau
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}, "reasoning_effort": "none"},
        })


async def list_servers(user_id: str) -> list[dict]:
    servers = await repo.list_servers(user_id)
    statuses = await asyncio.gather(*(_status(s) for s in servers))
    return [_view(server, status) for server, status in zip(servers, statuses)]


async def connect(user_id: str, raw_url: str, api_key: str) -> dict:
    url, api_key = normalize_url(raw_url), api_key.strip()
    if await repo.count_others(user_id, url) >= MAX_SERVERS:
        raise ServerError(f"Mỗi tài khoản chỉ kết nối được {MAX_SERVERS} máy chủ, hãy gỡ bớt")
    if not api_key.isascii() or not api_key.isprintable():
        raise ServerError("API key không hợp lệ")
    server = await repo.save_server(user_id, url, api_key, await fetch_models(url, api_key))
    status = _statuses[server.id] = _Status(None, time.monotonic())
    return _view(server, status)


async def disconnect(user_id: str, server_id: str) -> bool:
    _statuses.pop(server_id, None)
    return await repo.delete_server(server_id, user_id)


async def find_provider(user_id: str, model_id: str) -> ServerProvider | None:
    """Model trên máy chủ của chính người dùng, None nếu không có hoặc máy chủ không hoạt động."""
    for server in await repo.list_servers(user_id):
        if model_id.startswith(f"server:{server.id}:"):
            if (await _status(server)).error:
                return None
            providers = (_provider(server, m) for m in server.models)
            return next((p for p in providers if p.model_id == model_id), None)
    return None


def explain(error: Exception) -> str:
    """Lời giải thích cho người dùng khi máy chủ lỗi giữa lúc chat."""
    if isinstance(error, APIStatusError):
        detail = str(error).lower()
        if "context" in detail or "too long" in detail:
            return "Hội thoại dài quá giới hạn của mô hình này. Hãy mở đoạn chat mới hoặc chọn mô hình khác."
        if "tool" in detail:
            return ("Máy chủ mô hình chưa bật gọi công cụ (tool calling) nên không tra cứu được. "
                    "Hãy bật tính năng này hoặc chọn mô hình khác.")
        return f"Máy chủ mô hình báo lỗi HTTP {error.status_code}. Hãy thử lại hoặc chọn mô hình khác."
    if isinstance(error, (APIConnectionError, httpx.HTTPError, TimeoutError)):
        return "Mất kết nối tới máy chủ mô hình hoặc máy chủ trả lời quá chậm. Hãy thử lại hoặc chọn mô hình khác."
    return "Máy chủ mô hình không trả lời được. Hãy thử lại hoặc chọn mô hình khác."
