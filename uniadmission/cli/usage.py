"""Thống kê token và tiền đã dùng: `make usage`, hoặc `make usage DAYS=7`. Chỉ đọc database, không gọi model.

Token cache rẻ hơn nhiều nên được tách riêng. Hội thoại đã bị xoá và câu gặp lỗi không được tính.
"""

import argparse
import asyncio
from collections import defaultdict
from typing import Iterable

from uniadmission.database.connection import engine, run_migrations
from uniadmission.database.repositories import chats
from uniadmission.llm.usage import total_cost
from uniadmission.tools.web import SCAN_READER

WEB_AGENT = "Tìm web"
COUNTS = ("calls", "measured", "input", "cached", "output")


def kind(usage: dict, steps: list) -> str:
    if any(name.startswith(WEB_AGENT) for name in usage):
        return "có tìm web"
    return "tra kho dữ liệu" if steps else "không tra cứu"


def _sum(parts: Iterable[dict]) -> dict:
    parts = list(parts)
    return {**{key: sum(p[key] for p in parts) for key in COUNTS}, "cost": total_cost(dict(enumerate(parts)))}


def summarize(rows: list[tuple[str, dict, list]]) -> list[str]:
    """`rows`: model, usage và steps của từng câu trả lời."""
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    parts: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for model_id, usage, steps in rows:
        if scan := usage.get(SCAN_READER):  # Luôn do DeepSeek đọc, dù câu hỏi dùng model nào
            usage = {name: used for name, used in usage.items() if name != SCAN_READER}
            if scan["calls"]:
                groups[SCAN_READER, "tất cả"].append(scan)
        total = _sum(usage.values())
        groups[model_id, "tất cả"].append(total)
        groups[model_id, kind(usage, steps)].append(total)
        for name, used in usage.items():
            parts[model_id, name].append(used)
    lines, last = [], None
    for (model_id, name), totals in sorted(groups.items(), key=lambda g: (g[0][0], g[0][1] != "tất cả", g[0][1])):
        if model_id != last:
            if last:
                lines += _by_part(last, parts)
            lines += ["", model_id, _header("câu", "input/câu")]
            last = model_id
        s = _sum(totals)
        lines.append(_row(name, totals, f"{s['input'] // len(totals):,}"))
        if name == "tất cả" and s["calls"] > s["measured"]:
            lines.append(f"  ({s['calls'] - s['measured']} lượt không rõ số token: bị dừng giữa chừng hoặc máy chủ không báo)")
    if last:
        lines += _by_part(last, parts)
    return lines[1:] or ["Chưa có câu trả lời nào được ghi số token."]


def _by_part(model_id: str, parts: dict[tuple[str, str], list[dict]]) -> list[str]:
    """Phần việc nào tốn bao nhiêu; chỉ có một phần thì không cần chia."""
    mine = {name: used for (model, name), used in parts.items() if model == model_id}
    return [_header("câu", "", "theo việc"), *(_row(name, mine[name]) for name in sorted(mine))] if len(mine) > 1 else []


def _header(count: str, last: str, name: str = "") -> str:
    return f"  {name:20}{count:>6}{'lượt gọi':>10}{'input mới':>12}{'input cache':>13}{'output':>10}{'USD':>10}{last:>11}".rstrip()


def _row(name: str, totals: list[dict], last: str = "") -> str:
    s = _sum(totals)
    cost = "-" if s["cost"] is None else f"{s['cost']:.4f}"
    return (f"  {name:20}{len(totals):6}{s['calls']:10}{s['input'] - s['cached']:12,}{s['cached']:13,}"
            f"{s['output']:10,}{cost:>10}{last:>11}").rstrip()


async def main() -> None:
    parser = argparse.ArgumentParser(description="Thống kê token và tiền đã dùng")
    parser.add_argument("--days", type=int, default=30, help="số ngày gần nhất")
    days = parser.parse_args().days
    await run_migrations()
    rows = await chats.list_usage(days)
    await engine.dispose()
    print(f"{days} ngày gần nhất\n" + "\n".join(summarize(rows)))


if __name__ == "__main__":
    asyncio.run(main())
