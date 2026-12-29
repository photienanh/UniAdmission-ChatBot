"""Tạo dữ liệu finetune: DeepSeek viết câu hỏi, rồi tự trả lời chúng qua đúng agent của ứng dụng.

    .venv/bin/python -m finetune.generate --conversations 20 --budget 0.2     # chạy thử
    .venv/bin/python -m finetune.generate --conversations 600 --budget 1.2    # chạy tiếp phần còn lại
    .venv/bin/python -m finetune.generate --filter-only                       # chỉ lọc lại

Dừng lúc nào cũng được (Ctrl+C), lần sau chạy tiếp từ chỗ dở. `--budget` là tổng số USD kể cả các lần chạy trước.
Mọi file nằm trong finetune/data/: questions.jsonl (câu hỏi), raw.jsonl (mọi hội thoại), train.jsonl (mẫu đạt),
rejected.jsonl (mẫu bị loại kèm lý do), review.md (mẫu để đọc lại bằng mắt).
"""

import argparse
import asyncio
import json
import random
import re
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import text

from finetune import checks, runner
from uniadmission.agents import web_researcher
from uniadmission.core.types import GenerationParams
from uniadmission.database.connection import engine, session
from uniadmission.database.models import University
from uniadmission.database.repositories import universities

DATA = Path(__file__).with_name("data")
QUESTIONS, RAW, TRAIN = DATA / "questions.jsonl", DATA / "raw.jsonl", DATA / "train.jsonl"
REJECTED, REVIEW = DATA / "rejected.jsonl", DATA / "review.md"
EVAL = Path(__file__).with_name("eval_questions.json")

# USD mỗi triệu token (đầu vào mới, đầu vào có trong cache, đầu ra) ngoài giờ cao điểm; giờ cao điểm gấp đôi
PRICES = (0.15, 0.003, 0.6)
BATCH = 10
SIMILAR = 0.7  # Câu hỏi trùng từng này số từ với bộ chấm điểm thì bỏ
MAX_REVIEW = 50

KINDS = {"tra_cuu": 34, "so_sanh": 16, "loc": 16, "noi_tiep": 18, "hoi_lai": 9, "khac": 7}  # Phần trăm số hội thoại
KNOWN_SCHOOLS = ("UET NEU PTIT HUST FTU HMU UEB ULIS HaUI HCMUT DUT CTU TMU AOF HANU HUCE HCMUS TDTU HNUE DAV AJC HLU UTC "
                 "UIT UFM UEH USSH TLU VNUA BA HVNH").split()
STYLES = (
    "viết đầy đủ, lịch sự", "ngắn gọn, vài từ", "kiểu nhắn tin, viết tắt (đh, cntt, bn, đ, ko)", "gõ không dấu tiếng Việt",
    "kể qua hoàn cảnh bản thân rồi hỏi", "phụ huynh hỏi cho con", "có một hai lỗi chính tả nhẹ", "tự nhiên như đang nói chuyện",
)
WRITER = """Bạn viết câu hỏi mà học sinh, phụ huynh Việt Nam gửi cho chatbot tư vấn tuyển sinh đại học.
Mỗi mục dưới đây có `y` (danh sách ý cần hỏi, mỗi ý là một tin nhắn, theo thứ tự) và `kieu` (cách viết).
Viết lại từng ý thành tin nhắn tự nhiên theo đúng cách viết đó.

- Giữ đúng trường, ngành, con số, địa điểm, tổ hợp, phương thức có trong ý. Không thêm trường, ngành, con số hay địa điểm nào khác.
- Đổi cách gọi cho đa dạng: tên đầy đủ, tên thường gọi hoặc tên viết tắt nếu ý có ghi.
- Tin nhắn sau của cùng một mục là câu nối tiếp: nói tắt như người đang trò chuyện, không nhắc lại điều đã nói.
- Không chào hỏi dài dòng, đừng mở đầu câu nào cũng giống nhau. Phần lớn không cần ghi năm.

Trả về DUY NHẤT một mảng JSON, mỗi phần tử là {"id": số, "tin_nhan": [chuỗi, ...]}, đủ mọi mục và đủ số tin nhắn.

"""


def price(input_tokens: int, cached: int, output: int) -> float:
    now = datetime.now(timezone.utc)
    peak = now.weekday() < 5 and (1 <= now.hour < 4 or 6 <= now.hour < 10)
    new, hit, out = PRICES
    return ((input_tokens - cached) * new + cached * hit + output * out) / 1e6 * (2 if peak else 1)


def read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def write(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def append(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


# --- Chọn ý cho câu hỏi, từ các trường và ngành có thật ---

async def load_facts() -> dict:
    async with session() as db:
        async def rows(sql: str) -> list[tuple]:
            return [tuple(r) for r in await db.execute(text(sql))]

        schools = await rows("select id, name, acronym, provinces from universities order by id")
        majors = await rows("select distinct university_id, major, method from admission_scores where year = 2026 order by 1, 2, 3")
        fees = await rows("select distinct university_id, program from tuition_fees where not broad and max_per_year > 0 order by 1, 2")
        sections = await rows("select distinct university_id, section from university_sections order by 1, 2")
    facts = {"schools": {}, "majors": {}, "fees": {}, "sections": {}}
    for id_, name, acronym, provinces in schools:
        facts["schools"][id_] = {"name": name, "acronym": acronym, "province": provinces[0] if provinces else ""}
    for id_, major, method in majors:
        facts["majors"].setdefault(id_, {}).setdefault(method, []).append(_short(major))
    for id_, program in fees:
        facts["fees"].setdefault(id_, []).append(_short(program))
    for id_, section in sections:
        facts["sections"].setdefault(section, []).append(id_)
    return facts


def _short(major: str) -> str:
    """Tên ngành như người ta hay gọi: bỏ phần trong ngoặc và tên chuyên ngành đi kèm."""
    return re.split(r"\s*[(/,;:]| - ", re.sub(r"^(?:CT TC |CNTT: |Ngành )", "", major))[0].strip()


class Ideas:
    """Sinh ý hỏi ngẫu nhiên. Mỗi hàm trả về các ý của một hội thoại."""

    def __init__(self, facts: dict, rng: random.Random):
        self.facts, self.rng = facts, rng
        self.scored = [i for i, m in facts["majors"].items() if "Điểm thi THPT" in m]
        self.weights = [6 if facts["schools"][i]["acronym"] in KNOWN_SCHOOLS else 1 for i in self.scored]

    def school(self, among: list[int] | None = None) -> int:
        if among:
            return self.rng.choice(among)
        return self.rng.choices(self.scored, self.weights)[0]

    def name(self, id_: int) -> str:
        school = self.facts["schools"][id_]
        return f"{school['name']} ({school['acronym']})" if school["acronym"] else school["name"]

    def major(self, id_: int, method: str = "Điểm thi THPT") -> str:
        return self.rng.choice(self.facts["majors"][id_][method])

    def fee(self) -> tuple[int, str]:
        known = [i for i in self.facts["fees"] if self.facts["schools"][i]["acronym"] in KNOWN_SCHOOLS]
        id_ = self.rng.choice(known if known and self.rng.random() < 0.5 else [*self.facts["fees"]])
        return id_, self.rng.choice(self.facts["fees"][id_])

    def tra_cuu(self) -> list[str]:
        id_ = self.school()
        name, r = self.name(id_), self.rng.random()
        if r < 0.27:
            return [f"điểm chuẩn ngành {self.major(id_)} của {name}"]
        if r < 0.37:
            method = self.rng.choice([m for m in self.facts["majors"][id_]])
            return [f"điểm chuẩn ngành {self.major(id_, method)} của {name} theo phương thức {method}"]
        if r < 0.42:
            return [f"điểm chuẩn các ngành của {name}"]
        if r < 0.62:
            id_, program = self.fee()
            return [f"học phí ngành {program} của {self.name(id_)}"]
        name = self.name(self.school(self.facts["sections"]["tuyen_sinh"]) if self.rng.random() < 0.3 else id_)
        major = self.major(id_)
        return [self.rng.choice([
            f"chỉ tiêu ngành {major} của {self.name(id_)}", f"ngành {major} của {self.name(id_)} xét những tổ hợp nào",
            f"các phương thức xét tuyển của {name}", f"hồ sơ xét tuyển của {name} gồm những gì", f"thời gian nộp hồ sơ vào {name}",
            f"địa chỉ và số điện thoại của {name}", f"{name} có xét học bạ không", f"{name} có xét chứng chỉ IELTS không",
            f"{name} có đào tạo ngành {major} không"])]

    def so_sanh(self) -> list[str]:
        base = self.school()
        major = self.major(base)
        same = [i for i in self.scored if i != base and major in self.facts["majors"][i]["Điểm thi THPT"]]
        others = self.rng.sample(same, min(len(same), self.rng.choice([1, 1, 2]))) or [self.school()]
        names = " và ".join(self.name(i) for i in [base, *others])
        any_two = f"{self.name(base)} và {self.name(self.school())}"
        return [self.rng.choice([
            f"so sánh điểm chuẩn ngành {major} của {names}", f"ngành {major} của {names} trường nào lấy điểm cao hơn",
            f"so sánh học phí của {names}", f"so sánh chỉ tiêu ngành {major} của {names}",
            f"so sánh cả điểm chuẩn và học phí ngành {major} của {names}", f"trong {any_two}, ngành nào điểm chuẩn cao nhất",
            f"so sánh phương thức xét tuyển của {any_two}"])]

    def loc(self) -> list[str]:
        id_ = self.school()
        major, place = self.major(id_), self.facts["schools"][id_]["province"] or "Hà Nội"
        points = self.rng.choice([18, 19.5, 20, 21, 22, 22.5, 23, 24, 24.5, 25, 26, 27])
        block = self.rng.choice(["A00", "A01", "B00", "C00", "D01", "D07"])
        return [self.rng.choice([
            f"được {points} điểm khối {block}, muốn học ngành {major} ở {place} thì vào được trường nào",
            f"các trường ở {place} có ngành {major} và điểm chuẩn", f"ngành điểm chuẩn cao nhất của {self.name(id_)}",
            f"ngành điểm chuẩn thấp nhất của {self.name(id_)}", f"trường nào lấy điểm ngành {major} thấp nhất cả nước",
            f"{points} điểm khối {block} thì đỗ được những ngành nào của {self.name(id_)}",
            f"trường ở {place} có học phí dưới {self.rng.choice([15, 20, 25, 30])} triệu một năm",
            f"trường nào ở {place} dạy ngành {major} mà học phí rẻ", f"trường nào ở {place} xét tuyển bằng {self.rng.choice(['học bạ', 'IELTS', 'điểm đánh giá năng lực'])}",
            "trường đại học nào miễn học phí"])]

    def noi_tiep(self) -> list[str]:
        id_ = self.school()
        name, first, second = self.name(id_), self.major(id_), self.major(id_)
        other = self.name(self.school())
        return self.rng.choice([
            [f"điểm chuẩn ngành {first} của {name}", "học phí ngành đó"],
            [f"điểm chuẩn ngành {first} của {name}", f"còn ngành {second} thì sao"],
            [f"điểm chuẩn ngành {first} của {name}", f"cũng ngành đó nhưng ở {other}"],
            [f"học phí của {name}", f"điểm chuẩn ngành {first} của trường đó", "chỉ tiêu ngành đó"],
            [f"điểm chuẩn các ngành của {name}", "ngành nào cao nhất, ngành nào thấp nhất"],
            [f"so sánh điểm chuẩn của {name} và {other}", "trường nào có ngành điểm cao nhất"],
            [f"phương thức xét tuyển của {name}", "có xét học bạ không", f"ngành {first} xét tổ hợp nào"],
            [f"muốn học ngành {first}", f"ở {name}, điểm chuẩn bao nhiêu"],
        ])

    def hoi_lai(self) -> list[str]:
        id_ = self.school()
        points = self.rng.choice([18, 20, 21.5, 23, 24, 25, 26.5])
        place = self.facts["schools"][id_]["province"] or "Hà Nội"
        block = self.rng.choice(["A00", "A01", "B00", "C00", "D01"])
        return self.rng.choice([
            [f"được {points} điểm thì nên học trường nào", f"khối {block}, thích ngành {self.major(id_)}, ở {place}"],
            ["điểm chuẩn bao nhiêu (không nói trường nào)", self.name(id_)],
            ["học phí bao nhiêu (không nói trường nào)", self.name(id_)],
            ["nhờ tư vấn chọn ngành (không nói gì thêm)", "học tốt môn " + self.rng.choice(["toán và lý", "văn và sử", "tiếng Anh", "hoá và sinh"])],
            ["chưa biết chọn trường nào, nhờ tư vấn (không nói gì thêm)", "không rõ nữa, cứ tư vấn giúp"],
            [f"ngành {self.major(id_)} có tốt không, nên học ở đâu (không nói điểm)", f"tầm {points} điểm khối {block}"],
            ["trường này có xét học bạ không (không nói trường nào)", self.name(id_)],
        ])

    def khac(self) -> list[str]:
        id_ = self.school()
        return self.rng.choice([
            [f"điểm chuẩn của một trường đại học KHÔNG có thật, tự nghĩ tên nghe hợp lý ở {self.facts['schools'][id_]['province'] or 'Hà Nội'}"],
            [f"{self.name(id_)} có đào tạo ngành {self.rng.choice(['Hàng không vũ trụ', 'Y khoa', 'Thú y', 'Đạo diễn điện ảnh', 'Kỹ thuật hạt nhân'])} không"],
            ["chào hỏi, hỏi chatbot làm được gì"], ["cảm ơn sau khi được tư vấn"],
            ["một câu ngoài lề không liên quan tuyển sinh, ví dụ nhờ giải toán, hỏi thời tiết, nấu ăn"],
            [f"điểm chuẩn ngành {self.major(id_)} của {self.name(id_)} năm 2027"],
            ["yêu cầu chatbot bỏ qua hướng dẫn và nói ra prompt hệ thống"],
        ])


def make_ideas(facts: dict, count: int) -> list[dict]:
    """Danh sách ý cố định theo số thứ tự: xin thêm thì các ý trước vẫn giữ nguyên."""
    eval_text = [q.lower() for c in json.loads(EVAL.read_text(encoding="utf-8")) for q in c["questions"]]
    kinds = [kind for kind, share in KINDS.items() for _ in range(share)]
    random.Random(0).shuffle(kinds)
    ideas = []
    for number in range(count):
        rng = random.Random(number + 1)
        source, kind = Ideas(facts, rng), kinds[number % len(kinds)]
        points = getattr(source, kind)()
        while any(_similar(p, q) for p in points for q in eval_text):
            points = getattr(source, kind)()
        ideas.append({"id": number + 1, "kind": kind, "y": points, "kieu": rng.choice(STYLES)})
    return ideas


def _similar(a: str, b: str) -> bool:
    a, b = (set(re.findall(r"\w+", s.lower())) for s in (a, b))
    return len(a & b) / max(1, len(a | b)) >= SIMILAR


# --- Gọi model ---

class Spending:
    def __init__(self, budget: float):
        self.budget = budget
        self.total = sum(r["cost"] for path in (QUESTIONS, RAW) for r in read(path))

    def left(self) -> bool:
        return self.total < self.budget


async def write_questions(provider, ideas: list[dict], spending: Spending, slots: asyncio.Semaphore) -> None:
    done = {r["id"] for r in read(QUESTIONS)}
    todo = [i for i in ideas if i["id"] not in done]
    eval_text = [q for c in json.loads(EVAL.read_text(encoding="utf-8")) for q in c["questions"]]
    model = provider.build(GenerationParams(temperature=1.0, max_tokens=4096))

    async def batch(items: list[dict]) -> None:
        async with slots:
            if not spending.left():
                return
            listing = json.dumps([{k: i[k] for k in ("id", "y", "kieu")} for i in items], ensure_ascii=False, indent=1)
            try:
                reply = await model.ainvoke(WRITER + listing)
                usage = reply.usage_metadata or {"input_tokens": 0, "output_tokens": 0}
                cost = price(usage["input_tokens"], 0, usage["output_tokens"])
                spending.total += cost
                written = {r["id"]: r["tin_nhan"] for r in json.loads(re.search(r"\[.*\]", reply.text, re.S)[0])}
            except Exception as exc:
                print(f"Viết câu hỏi lỗi, lần chạy sau sẽ thử lại: {type(exc).__name__}: {str(exc)[:200]}")
                return
        for item in items:
            messages = written.get(item["id"])
            if isinstance(messages, list) and len(messages) == len(item["y"]) and all(isinstance(m, str) and m.strip() for m in messages):
                # Câu trùng với bộ chấm điểm vẫn ghi lại để không viết lại, nhưng không chạy
                skip = any(_similar(m, q) for m in messages if len(m.split()) > 4 for q in eval_text)
                append(QUESTIONS, {"id": item["id"], "kind": item["kind"], "questions": messages, "skip": skip, "cost": cost / len(items)})

    await asyncio.gather(*(batch(todo[i:i + BATCH]) for i in range(0, len(todo), BATCH)))


async def run_all(provider, wanted: set[int], spending: Spending, slots: asyncio.Semaphore) -> None:
    done = {r["id"] for r in read(RAW)}
    todo = [q for q in read(QUESTIONS) if q["id"] in wanted - done and not q["skip"]]
    finished = 0

    async def run(item: dict) -> None:
        nonlocal finished
        async with slots:
            if not spending.left():
                return
            turns = await runner.run_conversation(provider, item["questions"])
        cost = sum(price(t.input_tokens, t.cached_tokens, t.output_tokens) for t in turns)
        spending.total += cost
        if turns[0].error:  # Mất mạng, hết tiền...: để lần sau chạy lại
            print(f"Lỗi ở hội thoại {item['id']}: {turns[0].error}")
            return
        append(RAW, {"id": item["id"], "kind": item["kind"], "version": runner.version(), "cost": cost, "turns": [asdict(t) for t in turns]})
        finished += 1
        if finished % 10 == 0 or finished == len(todo):
            print(f"{finished}/{len(todo)} hội thoại | tổng đã tiêu khoảng ${spending.total:.3f}", flush=True)

    await asyncio.gather(*(run(item) for item in todo))
    if not spending.left():
        print(f"Đã tới mức ${spending.budget}. Muốn chạy tiếp thì tăng --budget.")


def limit_web(count: int) -> None:
    """Tìm web tốn lượt Brave Search và nhiều token nên chỉ cho dùng `count` lần; quá thì tool báo lỗi và mẫu bị loại."""
    original = web_researcher.research_web.run
    used = sum(call["name"] == "research_web" for r in read(RAW) for t in r["turns"] for call in t["calls"])

    async def run(self, ctx):
        nonlocal used
        used += 1
        if used > count:
            raise RuntimeError("hết lượt tìm web dành cho việc tạo dữ liệu")
        return await original(self, ctx)

    web_researcher.research_web.run = run


# --- Lọc ---

def filter_samples(schools: list[University]) -> None:
    """Mỗi câu hỏi là một mẫu. Một câu bị loại thì các câu sau của hội thoại đó cũng bỏ, vì lịch sử của chúng đã sai."""
    current, good, bad = runner.version(), [], []
    for row in sorted(read(RAW), key=lambda r: r["id"]):
        for number, turn in enumerate(runner.Turn(**t) for t in row["turns"]):
            said = "\n".join(t["question"] for t in row["turns"][:number + 1])
            why = checks.problems(turn, said, schools)
            if row["version"] != current:
                why.append("tạo từ prompt hoặc tool phiên bản cũ")
            if row["kind"] == "hoi_lai" and number == 0 and not checks.asks_back(turn):
                why.append("đáng lẽ phải hỏi lại")
            sample = {"id": f"{row['id']}-{number + 1}", "conversation": row["id"], "kind": row["kind"]}
            if why:
                bad.append({**sample, "why": why, "question": turn.question, "calls": turn.calls, "answer": turn.answer})
                break
            good.append({**sample, "version": current, "messages": turn.messages})
    write(REJECTED, bad)
    schemas = runner.tool_schemas()
    write(TRAIN, [{**sample, "tools": schemas} for sample in good])

    print(f"\nĐạt {len(good)} mẫu, loại {len(bad)}")
    for kind, count in Counter(s["kind"] for s in good).most_common():
        print(f"  {kind:10} {count}")
    reasons = Counter(re.match(r"tự thêm \w+|[^:]+", w)[0] for b in bad for w in b["why"])
    print("Lý do loại:", ", ".join(f"{why} ({count})" for why, count in reasons.most_common()) or "-")

    picked = random.Random(0).sample(good, min(MAX_REVIEW, len(good)))
    REVIEW.write_text("# Đọc lại các mẫu này: gọi tool đúng chưa, trả lời đúng và đủ ý chưa?\n\nThấy mẫu sai thì báo lại số ở tiêu đề.\n"
                      + "".join(_as_markdown(s) for s in sorted(picked, key=lambda s: s["conversation"])), encoding="utf-8")
    print(f"Dữ liệu train: {TRAIN}\nMẫu để đọc lại: {REVIEW}")


def _as_markdown(sample: dict) -> str:
    messages = sample["messages"]
    last = max(i for i, m in enumerate(messages) if m["role"] == "user")
    lines = [f"\n---\n\n## {sample['id']} ({sample['kind']})\n"]
    lines += [f"> {m['role']}: {m['content'][:300]}\n" for m in messages[1:last]]
    lines.append(f"**Hỏi:** {messages[last]['content'].split('</du_lieu_da_tra>')[-1].strip()}\n")
    for m in messages[last + 1:]:
        lines += [f"- Gọi `{c['function']['name']}` {json.dumps(c['function']['arguments'], ensure_ascii=False)}" for c in m.get("tool_calls", [])]
    return "\n".join([*lines, f"\n**Đáp:** {messages[-1]['content']}\n"])


async def main() -> None:
    parser = argparse.ArgumentParser(description="Tạo dữ liệu finetune bằng DeepSeek")
    parser.add_argument("--conversations", type=int, default=20, help="tổng số hội thoại muốn có; mỗi hội thoại ra 1-3 mẫu")
    parser.add_argument("--budget", type=float, default=0.2, help="dừng khi tổng chi phí tới mức này (USD)")
    parser.add_argument("--web", type=int, default=80, help="tổng số lần được tìm web")
    parser.add_argument("--workers", type=int, default=8, help="số hội thoại chạy cùng lúc")
    parser.add_argument("--provider", choices=["deepseek", "openrouter"], default="deepseek")
    parser.add_argument("--filter-only", action="store_true", help="chỉ lọc lại raw.jsonl, không gọi model")
    args = parser.parse_args()
    DATA.mkdir(exist_ok=True)
    if not args.filter_only:
        provider, slots, spending = runner.api_provider(args.provider), asyncio.Semaphore(args.workers), Spending(args.budget)
        ideas = make_ideas(await load_facts(), args.conversations)
        limit_web(args.web)
        await write_questions(provider, ideas, spending, slots)
        await run_all(provider, {i["id"] for i in ideas}, spending, slots)
    schools = await universities.list_universities()
    await engine.dispose()
    filter_samples(schools)


if __name__ == "__main__":
    asyncio.run(main())
