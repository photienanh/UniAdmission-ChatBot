"""Đo chất lượng tìm kiếm trên kho dữ liệu thật: `make eval-rag`. Chạy sau mỗi lần sửa uniadmission/rag/ hoặc SEARCH.

queries.json: `queries` là từ khoá do agent (DeepSeek) viết, `expected` là các trường đáp ứng `need`, do DeepSeek đọc
từng mục của từng trường rồi gắn nhãn (12/2026). Nhãn có thể sai vài chỗ, nên chỉ dùng để so sánh các cách tìm.
Nhãn dựa trên dữ liệu 08/2025 của các trường ở Hà Nội, nên chỉ tìm trong Hà Nội; trường nay đã đổi số liệu sẽ bị tính là sai.
Câu hỏi về số tiền có thêm `find_tuition`: tham số của tool đó, được đo riêng ở cuối.
"""

import asyncio
import json
from collections import defaultdict
from pathlib import Path

from uniadmission.database.connection import engine
from uniadmission.rag.search import search
from uniadmission.tools.base import RunContext
from uniadmission.tools.universities import find_tuition

LABELLED = ["Hà Nội"]


def recall(found: list[str], expected: list[str], k: int) -> float:
    return len(set(found[:k]) & set(expected)) / min(k, len(expected))


async def _tuition_schools(args: dict) -> set[str]:
    text = await find_tuition(**args, provinces=LABELLED).run(RunContext())
    return {line.split(" | ")[0].removeprefix("| ") for line in text.splitlines() if line.startswith("| ")} - {"Trường"}


async def main() -> None:
    cases = json.loads(Path(__file__).with_name("queries.json").read_text(encoding="utf-8"))
    scores = defaultdict(list)
    for case in cases:
        rows = await search(case["queries"], case["topic"], limit=25, provinces=LABELLED)
        found = [row.name for row in rows]
        result = recall(found, case["expected"], 12), recall(found, case["expected"], 25)
        scores[case["topic"]].append(result)
        scores["TẤT CẢ"].append(result)
        print("{:5.2f} {:5.2f}  {}".format(*result, case["question"]))
    tables = [(case, await _tuition_schools(case["find_tuition"])) for case in cases if "find_tuition" in case]
    await engine.dispose()
    print("\n  @12   @25  (tỉ lệ trường đúng nằm trong 12 và 25 kết quả đầu)")
    for topic, results in scores.items():
        print("{:5.2f} {:5.2f}  {}".format(*(sum(r) / len(r) for r in zip(*results)), topic))
    print("\nfind_tuition: số trường đúng tìm được / số trường đúng / số trường trả về")
    for case, found in tables:
        expected = set(case["expected"])
        print(f"{len(found & expected):3} /{len(expected):3} /{len(found):3}  {case['question']}")
        print(f"      thiếu: {', '.join(sorted(expected - found)) or '-'}")
        print(f"      ngoài nhãn: {', '.join(sorted(found - expected)) or '-'}")


if __name__ == "__main__":
    asyncio.run(main())
