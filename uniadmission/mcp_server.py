"""MCP server: mở các tool tra cứu cho ứng dụng khác (Claude Desktop, IDE...) qua stdio. Chạy: `make mcp`."""

import asyncio
import logging

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from pydantic import ValidationError

from uniadmission.core.config import settings
from uniadmission.database.connection import engine
from uniadmission.tools.base import RunContext, Tool, ToolError
from uniadmission.tools.universities import LATEST_SCORE_YEAR, SCORES_DATE, UNIVERSITY_TOOLS
from uniadmission.tools.web import WEB_TOOLS

logger = logging.getLogger(__name__)

MAX_PAGES = 1000


def create_server() -> Server:
    available = {t.__name__: t for t in (*UNIVERSITY_TOOLS, *(WEB_TOOLS if settings.brave_api_key else ()))}
    # Một tiến trình phục vụ một client, nên read_page nhớ được các trang search_web đã trả về
    web_results: dict[str, dict] = {}

    async def list_tools(_ctx, _params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[
            types.Tool(name=name, description=tool.__doc__, input_schema=tool.model_json_schema())
            for name, tool in available.items()])

    async def call_tool(_ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        run = RunContext(web_results=web_results, pages_left=MAX_PAGES)
        try:
            text, failed = await _run_tool(available, params.name, params.arguments or {}, run), False
        except (ToolError, ValidationError) as exc:
            text, failed = str(exc), True
        except Exception:
            logger.exception("Tool %s lỗi", params.name)
            text, failed = "Công cụ gặp lỗi.", True
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=failed)

    return Server(
        "uniadmission", on_list_tools=list_tools, on_call_tool=call_tool,
        instructions=f"Tra cứu tuyển sinh các trường đại học cả nước, số liệu đến năm {LATEST_SCORE_YEAR} (cập nhật {SCORES_DATE:%m/%Y}).")


async def _run_tool(available: dict[str, type[Tool]], name: str, arguments: dict, run: RunContext) -> str:
    if name not in available:
        raise ToolError(f"Không có tool '{name}'.")
    return await available[name](**arguments).run(run)


async def main() -> None:
    server = create_server()
    try:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
