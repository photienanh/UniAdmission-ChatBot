"""Chặn gọi vào mạng nội bộ khi đọc trang web."""

import asyncio
import base64
import gzip
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from uniadmission.core import net
from uniadmission.core.config import settings
from uniadmission.llm import providers
from uniadmission.tools import pdf, web
from uniadmission.tools.base import RunContext, ToolError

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
        status = headers.get("Status") or ("302 Found" if "Location" in headers else "200 OK")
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
    assert "Học bổng 10 triệu" in (await web._fetch_page(f"{site.url}/a")).text
    # Chuyển hướng tương đối vẫn giữ tên miền, không biến thành IP
    host = site.url.removeprefix("http://")
    assert site.seen == [("/a", host), ("/b", host)]


async def test_internal_pages_are_never_read(site):
    site.pages.update({"/": ({"Location": f"{site.internal}/admin"}, b""), "/admin": ({}, HTML.encode())})
    for url in (site.url + "/", site.internal + "/admin"):
        with pytest.raises(net.BlockedAddress):
            await web._fetch_page(url)
    assert [path for path, _ in site.seen] == ["/"]


async def test_error_pages_are_not_content(site):
    site.pages["/cu"] = ({"Status": "404 Not Found"}, HTML.encode())
    assert (await web._fetch_page(f"{site.url}/cu")).text == ""


async def test_page_download_is_bounded(site, monkeypatch):
    monkeypatch.setattr(web, "MAX_PAGE_BYTES", 1000)
    site.pages.update({"/big": ({}, b"x" * 5_000_000), "/loop": ({"Location": "/loop"}, b""),
                       "/zstd": ({"Content-Encoding": "zstd"}, b"x"), "/pdf": ({"Content-Type": "application/pdf"}, b"x"),
                       "/huge": ({"Content-Type": "application/pdf"}, b"%PDF" + b"x" * 5000)})
    monkeypatch.setattr(web, "MAX_PDF_BYTES", 2000)
    assert len(await web._download(f"{site.url}/big")) == 1000
    for path in ("/loop", "/zstd", "/pdf", "/huge"):  # /pdf không phải PDF thật
        assert await web._download(site.url + path) == b""
    assert [path for path, _ in site.seen].count("/loop") == web.MAX_REDIRECTS + 1


def make_pdf(*lines: str) -> bytes:
    """PDF một trang; không có dòng nào thì như một bản scan."""
    content = "BT /F1 12 Tf 20 700 Td 14 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
    objects = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
               "<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
               f"<</Length {len(content)}>>stream\n{content}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    body, offsets = "%PDF-1.4\n", []
    for number, item in enumerate(objects, 1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{item}\nendobj\n"
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    return (f"{body}xref\n0 6\n0000000000 65535 f \n{table}trailer<</Size 6/Root 1 0 R>>\nstartxref\n{len(body)}\n%%EOF").encode()


def test_badly_recognized_pdf_counts_as_a_scan():
    good = "CONG KHAI QUY NAM 2025 so du cac quy theo quy dinh"
    assert pdf.extract_text(make_pdf(good)) == good
    with pytest.raises(pdf.ScannedPdf):
        pdf.extract_text(make_pdf("TRUONG D~I HQC KY THU~T Bi~u 2 CONG KHAI QUY D~C THU"))


async def test_pdf_linked_from_a_page_can_be_read(site, monkeypatch):
    monkeypatch.setattr(settings, "deepseek_api_key", "")  # Không có key thì không nhận dạng được bản scan
    pdf_type = {"Content-Type": "application/pdf"}
    links = ('<a href="/f/Muc-hoc_bong.pdf#page=2">tại đây</a><a href="/f/Muc-hoc_bong.pdf">lặp</a><a href="scan.pdf">Scan</a>'
             f'<a href="{site.internal}/mat.pdf">x</a><a href="file:///etc/a.pdf">y</a><a href="/khac.docx">z</a><a href="">rỗng</a><a href="http://[x.pdf">w</a>')
    site.pages.update({
        "/tin": ({}, HTML.replace("</article>", f"</article>{links}").encode()),
        "/f/Muc-hoc_bong.pdf": (pdf_type, make_pdf("Loai gioi: 3.600.000 dong moi thang", "Loai kha: 3.400.000 dong moi thang")),
        "/scan.pdf": (pdf_type, make_pdf()), "/mat.pdf": (pdf_type, make_pdf("bi mat cua truong"))})
    page, file, scan = f"{site.url}/tin", f"{site.url}/f/Muc-hoc_bong.pdf", f"{site.url}/scan.pdf"
    ctx = RunContext(pages_left=2, web_results={page: {"url": page, "title": "Tin"}})
    with pytest.raises(ToolError, match="Chỉ đọc được URL"):  # Chưa đọc trang thì chưa có link
        await web.read_page(url=file).run(ctx)
    text = await web.read_page(url=page).run(ctx)
    assert "Học bổng 10 triệu" in text and f"tại đây (Muc hoc bong): {file}\n" in text
    assert set(ctx.web_results) == {page, file, scan, f"{site.internal}/mat.pdf"}

    with pytest.raises(ToolError, match="bản scan"):
        await web.read_page(url=scan).run(ctx)
    with pytest.raises(ToolError, match="Không đọc được"):  # Link tới mạng nội bộ vẫn bị chặn
        await web.read_page(url=f"{site.internal}/mat.pdf").run(ctx)
    assert "/mat.pdf" not in [path for path, _ in site.seen]
    assert ctx.pages_left == 1  # File không đọc được thì không tính
    assert "Loai gioi: 3.600.000 dong moi thang\nLoai kha" in await web.read_page(url=file).run(ctx)
    assert ctx.sources[-1]["title"] == "tại đây (Muc hoc bong) - Tin" and "File PDF" not in ctx.sources[0]["text"]


@pytest.fixture
def reader(monkeypatch):
    """Model đọc ảnh: `calls` là các nơi đã được gọi, `failing` là các nơi bị lỗi."""
    fake = SimpleNamespace(calls=[], failing=set())

    def build(provider, params=None, **kwargs):
        async def ainvoke(messages):
            fake.calls.append(provider.id)
            await asyncio.sleep(0.01)
            image = messages[0].content[1]["image_url"]["url"]
            assert base64.b64decode(image.removeprefix("data:image/jpeg;base64,")).startswith(b"\xff\xd8")
            if provider.id in fake.failing:
                raise RuntimeError("quá tải")
            return AIMessage("| Luật | 27.5 |", usage_metadata={"input_tokens": 100, "output_tokens": 10, "total_tokens": 110})
        return SimpleNamespace(ainvoke=ainvoke)

    monkeypatch.setattr(providers.LLMProvider, "build", build)
    monkeypatch.setattr(settings, "openrouter_api_key", "test")
    return fake


def scanned(pages: int) -> bytes:
    document = pdf.pypdfium2.PdfDocument.new()
    for _ in range(pages):
        document.new_page(600, 800)
    file = pdf.io.BytesIO()
    document.save(file)
    return file.getvalue()


async def test_scanned_pdf_is_read_once(site, reader):
    site.pages["/scan.pdf"] = ({"Content-Type": "application/pdf"}, scanned(10))
    url = f"{site.url}/scan.pdf"

    def context():
        return RunContext(pages_left=2, web_results={url: {"url": url, "title": "Đề án"}})

    first, second, later = context(), context(), context()
    texts = await asyncio.gather(web.read_page(url=url).run(first), web.read_page(url=url).run(second))
    assert reader.calls == ["openrouter"] * pdf.MAX_SCANNED_PAGES  # Hai người cùng đọc một lúc vẫn chỉ trả tiền một lần
    assert texts[0] == texts[1] == await web.read_page(url=url).run(later)
    assert len(reader.calls) == pdf.MAX_SCANNED_PAGES
    assert "nhận dạng từ ảnh scan, chỉ gồm 8 trang đầu trong 10 trang" in texts[0] and texts[0].count("| Luật | 27.5 |") == 8
    assert sorted(c.usage[web.SCAN_READER]["input"] for c in (first, second, later)) == [0, 0, 800]


def picture(width: int, height: int, color: str = "white") -> bytes:
    file = pdf.io.BytesIO()
    pdf.Image.new("RGB", (width, height), color).save(file, "PNG")
    return file.getvalue()


async def test_text_photographed_in_a_page_can_be_read(site, reader, monkeypatch):
    images = ('<header><img src="/logo.png"></header><img src="/icon.png" width="20"><a href="/bai-khac"><img src="/the.png"></a>'
              '<p><a href="/QD-1.png"><img src="data:x" data-src="/QD-1.png"></a><img src="/QD-2.png"><img src="/banner.png">'
              f'<img src="{site.internal}/mat.png"><img src="/trang.png"></p>')
    png = {"Content-Type": "image/png"}
    site.pages.update({
        "/tin": ({}, HTML.replace("</article>", f"{images}</article>").encode()),
        "/dai": ({}, HTML.replace("</article>", f"<p>{'Nội dung dài của bài viết. ' * 100}</p>{images}</article>").encode()),
        "/QD-1.png": (png, picture(1200, 1700)), "/QD-2.png": (png, picture(1200, 1700, "gray")), "/banner.png": (png, picture(2000, 500)),
        "/trang.png": ({}, b"<html>khong phai anh</html>"), "/mat.png": (png, picture(1200, 1700))})
    url = f"{site.url}/tin"
    ctx = RunContext(pages_left=3, web_results={u: {"url": u, "title": "Tin"} for u in (url, f"{site.url}/dai")})
    text = await web.read_page(url=url).run(ctx)
    assert f"5 ảnh trong bài, có thể là ảnh chụp văn bản (QD-1.png): {url}{web.IMAGES}" in text and not reader.calls
    assert web.IMAGES not in await web.read_page(url=f"{site.url}/dai").run(ctx)  # Bài nhiều chữ thì ảnh chỉ để minh hoạ

    text = await web.read_page(url=url + web.IMAGES).run(ctx)
    assert len(reader.calls) == 2 and text.count("| Luật | 27.5 |") == 2  # Banner, ảnh giả và ảnh ở mạng nội bộ bị bỏ
    assert not {"/mat.png", "/logo.png", "/icon.png", "/the.png"} & {path for path, _ in site.seen}
    assert ctx.sources[-1]["url"] == url and "nhận dạng từ ảnh" in ctx.sources[-1]["text"]
    await web.read_page(url=url + web.IMAGES).run(RunContext(pages_left=1, web_results=ctx.web_results))
    assert len(reader.calls) == 2  # Lần sau lấy bản đã lưu

    monkeypatch.setattr(web, "MAX_IMAGE_BYTES", 10)
    with pytest.raises(ToolError, match="bản scan"):
        await web.read_page(url=url + web.IMAGES).run(RunContext(pages_left=1, web_results=ctx.web_results))


async def test_scanned_pdf_falls_back_to_deepseek(site, reader):
    site.pages["/scan.pdf"] = ({"Content-Type": "application/pdf"}, scanned(1))
    url = f"{site.url}/scan.pdf"
    ctx = RunContext(pages_left=1, web_results={url: {"url": url, "title": "Đề án"}})
    reader.failing = {"openrouter", "deepseek"}
    with pytest.raises(ToolError, match="bản scan"):
        await web.read_page(url=url).run(ctx)
    assert ctx.pages_left == 1
    reader.failing, reader.calls[:] = {"openrouter"}, []
    assert "| Luật | 27.5 |" in await web.read_page(url=url).run(ctx)  # Lần hỏng trước không được lưu
    assert reader.calls == ["openrouter", "deepseek"]
    used = ctx.usage[web.SCAN_READER]
    assert used.pop("cost") in (pytest.approx(21e-6), pytest.approx(42e-6))  # Giờ thường hoặc giờ cao điểm
    assert used == {"calls": 4, "measured": 1, "input": 100, "cached": 0, "output": 10}
