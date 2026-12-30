"""Gọi ra ngoài tới địa chỉ không tự kiểm soát (người dùng nhập, trang web tìm được) mà không lọt vào mạng nội bộ."""

import asyncio
import ipaddress
import socket

import httpx

_NAT64 = ipaddress.ip_network("64:ff9b::/96")  # 4 byte cuối là một địa chỉ IPv4


class BlockedAddress(httpx.ConnectError):
    pass


def is_allowed(address: str, allow_private: bool = False) -> bool:
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip in _NAT64:
        ip = ipaddress.IPv4Address(ip.packed[-4:])
    # 169.254.169.254 là nơi máy ảo trên cloud để lộ thông tin đăng nhập, nên không bao giờ được gọi
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return ip.is_global or allow_private


class _BoundedStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream, limit: int):
        self._stream, self._left = stream, limit

    async def __aiter__(self):
        async for part in self._stream:
            self._left -= len(part)
            if self._left < 0:
                raise httpx.ReadError("Phản hồi quá lớn")
            yield part

    async def aclose(self) -> None:
        await self._stream.aclose()


class GuardedTransport(httpx.AsyncHTTPTransport):
    """Chặn việc mượn server này để gọi vào mạng nội bộ của nó. Chạy cho từng request, kể cả khi chuyển hướng.

    Nối thẳng tới IP vừa kiểm tra, để tên miền không kịp trỏ sang IP khác sau khi kiểm tra.
    Có `max_bytes` thì phản hồi dài hơn bị ngắt, và phản hồi nén bị từ chối vì vài KB có thể bung thành hàng GB.
    """

    def __init__(self, allow_private: bool = False, max_bytes: int | None = None, **kwargs):
        super().__init__(**kwargs)
        self._allow_private, self._max_bytes = allow_private, max_bytes

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        try:
            found = await asyncio.get_running_loop().getaddrinfo(
                host, request.url.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise httpx.ConnectError(f"Không tìm thấy {host}", request=request) from exc
        error: httpx.TransportError = BlockedAddress("Địa chỉ nội bộ", request=request)
        # localhost thường có cả ::1 lẫn 127.0.0.1 mà máy chủ chỉ mở một, nên thử lần lượt
        for address in dict.fromkeys(a[4][0] for a in found if is_allowed(a[4][0], self._allow_private)):
            # Bản sao, vì chuyển hướng tương đối được tính từ URL của request gốc. Header Host vẫn là tên miền ban đầu
            direct = httpx.Request(
                request.method, request.url.copy_with(host=address), headers=request.headers, stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host})
            try:
                response = await super().handle_async_request(direct)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                error = exc
                continue
            if self._max_bytes is not None:
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    await response.aclose()
                    raise httpx.ReadError("Phản hồi bị nén", request=request)
                response.stream = _BoundedStream(response.stream, self._max_bytes)
            return response
        raise error
