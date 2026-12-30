"""Chặn gọi vào mạng nội bộ khi đọc trang web."""

import asyncio
import gzip

import pytest

from uniadmission.core import net
from uniadmission.tools import web

HTML = "<html><body><article><p>Học bổng 10 triệu đồng cho sinh viên năm nhất của trường.</p></article></body></html>"


@pytest.mark.parametrize("address, public, private", [
    ("8.8.8.8", True, True), ("127.0.0.1", False, True), ("::1", False, True), ("10.0.0.1", False, True),
    ("::ffff:127.0.0.1", False, True), ("169.254.169.254", False, False), ("0.0.0.0", False, False),
    ("64:ff9b::a9fe:a9fe", False, False), ("64:ff9b::808:808", True, True)])
def test_allowed_addresses(address, public, private):
    assert (net.is_allowed(address), net.is_allowed(address, allow_private=True)) == (public, private)


@pytest.fixture
async def site(monkeypatch):
    """127.0.0.1 đóng vai máy chủ công khai, 127.0.0.2 là mạng nội bộ. `pages`: đường dẫn → (header, nội dung)."""
    monkeypatch.setattr(net, "is_allowed", lambda address, allow_private=False: address == "127.0.0.1")
    pages, seen = {}, []

    async def handle(reader, writer):
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        path = head.split(" ")[1]
        seen.append((path, head.lower().split("host: ")[1].split("\r\n")[0]))
        headers, body = pages[path]
        status = "302 Found" if "Location" in headers else "200 OK"
        lines = "".join(f"{k}: {v}\r\n" for k, v in {"Content-Type": "text/html", **headers}.items())
        try:
            writer.write(f"HTTP/1.1 {status}\r\n{lines}Connection: close\r\n\r\n".encode() + body)
            await writer.drain()
            writer.close()
        except ConnectionError:
            pass

    server = await asyncio.start_server(handle, ["127.0.0.1", "127.0.0.2"], 0)
    # Hai địa chỉ nhận hai cổng khác nhau
    ports = {s.getsockname()[0]: s.getsockname()[1] for s in server.sockets}
    site = type("Site", (), {"pages": pages, "seen": seen, "url": f"http://localhost:{ports['127.0.0.1']}",
                             "internal": f"http://127.0.0.2:{ports['127.0.0.2']}"})
    yield site
    server.close()


async def test_page_is_read_through_redirects(site):
    site.pages.update({"/a": ({"Location": "/b"}, b""), "/b": ({"Content-Encoding": "gzip"}, gzip.compress(HTML.encode()))})
    assert "Học bổng 10 triệu" in await web._fetch_text(f"{site.url}/a")
    # Chuyển hướng tương đối vẫn giữ tên miền, không biến thành IP
    host = site.url.removeprefix("http://")
    assert site.seen == [("/a", host), ("/b", host)]


async def test_internal_pages_are_never_read(site):
    site.pages.update({"/": ({"Location": f"{site.internal}/admin"}, b""), "/admin": ({}, HTML.encode())})
    for url in (site.url + "/", site.internal + "/admin"):
        with pytest.raises(net.BlockedAddress):
            await web._fetch_text(url)
    assert [path for path, _ in site.seen] == ["/"]


async def test_page_download_is_bounded(site, monkeypatch):
    monkeypatch.setattr(web, "MAX_PAGE_BYTES", 1000)
    site.pages.update({"/big": ({}, b"x" * 5_000_000), "/loop": ({"Location": "/loop"}, b""),
                       "/zstd": ({"Content-Encoding": "zstd"}, b"x"), "/pdf": ({"Content-Type": "application/pdf"}, b"x")})
    assert len(await web._download(f"{site.url}/big")) == 1000
    for path in ("/loop", "/zstd", "/pdf"):
        assert await web._download(site.url + path) == b""
    assert [path for path, _ in site.seen].count("/loop") == web.MAX_REDIRECTS + 1
