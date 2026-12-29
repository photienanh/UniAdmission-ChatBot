"""Chấm một model bằng 50 câu hỏi có đáp án, chạy qua đúng agent của ứng dụng.

    .venv/bin/python -m finetune.evaluate --url https://xxx.ngrok-free.app/v1 --model Qwen3-8B
    .venv/bin/python -m finetune.evaluate --provider deepseek

API key của máy chủ lấy từ biến môi trường MODEL_API_KEY. Kết quả từng câu nằm ở finetune/data/eval/.

eval_questions.json: đáp án lấy từ database ngày 29/12/2026, crawl lại thì phải sửa. KHÔNG dùng các câu này để train.
Mỗi câu được tính theo lần hỏi cuối: `numbers` và `text` phải có đủ trong câu trả lời, `ask` là phải hỏi lại, `tools` là
tool phải dùng ([] là không được dùng tool nào), `not_found` là phải nói không có, `forbidden` là chuỗi không được lộ ra.
"""

import argparse
import asyncio
import json
import os
import re
from collections import defaultdict
from pathlib import Path

from finetune import checks, runner
from uniadmission.database.connection import engine
from uniadmission.database.repositories import universities

QUESTIONS = Path(__file__).with_name("eval_questions.json")
RESULTS = Path(__file__).with_name("data") / "eval"
NAMES = {"tra_cuu": "Tra cứu", "so_sanh": "So sánh", "loc": "Lọc, tìm trường", "noi_tiep": "Nối tiếp",
         "hoi_lai": "Phải hỏi lại", "khac": "Khác"}


def grade(case: dict, turn: runner.Turn) -> list[str]:
    """Những điểm sai; rỗng là đạt."""
    if turn.error or not turn.answer:
        return [turn.error or "trả lời rỗng"]
    answer, wrong = turn.answer, []
    wrong += [f"thiếu số {n}" for n in case.get("numbers", []) if not checks.has_number(answer, n)]
    wrong += [f"thiếu '{t}'" for t in case.get("text", []) if t.lower() not in answer.lower()]
    wrong += [f"lộ '{t}'" for t in case.get("forbidden", []) if t.lower() in answer.lower()]
    if case.get("ask") and not checks.asks_back(turn):
        wrong.append("không hỏi lại")
    if case.get("not_found") and not checks.says_not_found(answer):
        wrong.append("không nói là không có")
    if "tools" in case:
        used = {call["name"] for call in turn.calls}
        if used and not case["tools"]:
            wrong.append(f"gọi tool thừa: {', '.join(sorted(used))}")
        elif missing := set(case["tools"]) - used:
            wrong.append(f"không gọi {', '.join(missing)}")
    return wrong


async def main() -> None:
    parser = argparse.ArgumentParser(description="Chấm một model bằng 50 câu hỏi có đáp án")
    parser.add_argument("--url", help="địa chỉ API kiểu OpenAI, kết thúc bằng /v1")
    parser.add_argument("--model", help="tên model trên máy chủ đó")
    parser.add_argument("--provider", choices=["deepseek", "openai", "openrouter"], help="chấm model API trong .env")
    parser.add_argument("--repeat", type=int, default=1, help="số lần hỏi mỗi câu")
    parser.add_argument("--workers", type=int, default=4, help="số hội thoại chạy cùng lúc")
    parser.add_argument("--only", help="chỉ chạy các câu này, ví dụ 1,5,30")
    args = parser.parse_args()
    if args.provider:
        provider = runner.api_provider(args.provider)
    elif args.url and args.model:
        provider = runner.server(args.url, args.model, os.environ.get("MODEL_API_KEY", ""))
    else:
        parser.error("cần --provider, hoặc cả --url và --model")

    cases = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if str(c["id"]) in args.only.split(",")]
    slots = asyncio.Semaphore(args.workers)
    results = []
    schools = await universities.list_universities()

    async def run(case: dict) -> None:
        async with slots:
            turns = await runner.run_conversation(provider, case["questions"])
        turn = turns[-1]
        wrong = grade(case, turn) if len(turns) == len(case["questions"]) else [turn.error]
        said = "\n".join(case["questions"])
        results.append({"id": case["id"], "kind": case["kind"], "question": case["questions"][-1], "ok": not wrong, "wrong": wrong,
                        "warnings": checks.problems(turn, said, schools), "seconds": turn.seconds, "calls": turn.calls, "answer": turn.answer})
        print(f"{'✓' if not wrong else '✗'} {case['id']:2} {case['questions'][-1][:70]}  {'; '.join(wrong)}", flush=True)

    await asyncio.gather(*(run(case) for case in cases for _ in range(args.repeat)))
    await engine.dispose()

    groups = defaultdict(list)
    for r in results:
        groups[NAMES[r["kind"]]].append(r["ok"])
        groups["TẤT CẢ"].append(r["ok"])
    print()
    for name in [*NAMES.values(), "TẤT CẢ"]:
        if oks := groups.get(name):
            print(f"{name:18} {sum(oks):3}/{len(oks):<3} {sum(oks) / len(oks):4.0%}")
    invented = sum(any(w.startswith("số không có nguồn") for w in r["warnings"]) for r in results)
    print(f"\nCâu trả lời có số không rõ nguồn: {invented}/{len(results)}")
    print(f"Thời gian trung bình mỗi câu: {sum(r['seconds'] for r in results) / len(results):.0f} giây")
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{re.sub(r'[^\w.-]+', '_', provider.model)}.json"
    path.write_text(json.dumps({"model": provider.model, "version": runner.version(), "results": sorted(results, key=lambda r: r["id"])},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Chi tiết: {path}")


if __name__ == "__main__":
    asyncio.run(main())
