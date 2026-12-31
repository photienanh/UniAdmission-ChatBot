"""Thống kê token đã dùng: `make usage`, hoặc `make usage DAYS=7`. Chỉ đọc database, không gọi model.

Token cache rẻ hơn nhiều nên được tách riêng. Hội thoại đã bị xoá và câu gặp lỗi không được tính.
"""

import argparse
import asyncio
from collections import defaultdict

from uniadmission.database.connection import engine, run_migrations
from uniadmission.database.repositories import chats
from uniadmission.tools.web import SCAN_READER

WEB_AGENT = "Tìm web"


def kind(usage: dict, steps: list) -> str:
    if WEB_AGENT in usage:
        return "có tìm web"
    return "tra kho dữ liệu" if steps else "không tra cứu"


def summarize(rows: list[tuple[str, dict, list]]) -> list[str]:
    """`rows`: model, usage và steps của từng câu trả lời."""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for model_id, usage, steps in rows:
        if scan := usage.get(SCAN_READER):  # Luôn do DeepSeek đọc, dù câu hỏi dùng model nào
            usage = {name: used for name, used in usage.items() if name != SCAN_READER}
            if scan["calls"]:
                groups[SCAN_READER, "tất cả"].append(scan)
        total = {key: sum(agent[key] for agent in usage.values()) for key in ("calls", "measured", "input", "cached", "output")}
        groups[model_id, "tất cả"].append(total)
        groups[model_id, kind(usage, steps)].append(total)
    lines, last = [], None
    for (model_id, name), totals in sorted(groups.items(), key=lambda g: (g[0][0], g[0][1] != "tất cả", g[0][1])):
        if model_id != last:
            lines += ["", model_id, f"  {'':16}{'câu':>6}{'lượt gọi':>10}{'input mới':>12}{'input cache':>13}{'output':>10}{'input/câu':>11}"]
            last = model_id
        s = {key: sum(t[key] for t in totals) for key in totals[0]}
        lines.append(f"  {name:16}{len(totals):6}{s['calls']:10}{s['input'] - s['cached']:12,}{s['cached']:13,}"
                     f"{s['output']:10,}{s['input'] // len(totals):11,}")
        if name == "tất cả" and s["calls"] > s["measured"]:
            lines.append(f"  ({s['calls'] - s['measured']} lượt không rõ số token: bị dừng giữa chừng hoặc máy chủ không báo)")
    return lines[1:] or ["Chưa có câu trả lời nào được ghi số token."]


async def main() -> None:
    parser = argparse.ArgumentParser(description="Thống kê token đã dùng")
    parser.add_argument("--days", type=int, default=30, help="số ngày gần nhất")
    days = parser.parse_args().days
    await run_migrations()
    rows = await chats.list_usage(days)
    await engine.dispose()
    print(f"{days} ngày gần nhất\n" + "\n".join(summarize(rows)))


if __name__ == "__main__":
    asyncio.run(main())
