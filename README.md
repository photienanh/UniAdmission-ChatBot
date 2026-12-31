# UniAdmission-ChatBot

![Python](https://img.shields.io/badge/python-3.12+-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-green.svg)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-pgvector-336791.svg)
![vLLM](https://img.shields.io/badge/vLLM-Qwen3--4B-orange.svg)

Hệ thống AI agent tư vấn tuyển sinh đại học: agent điều phối tự tra kho dữ liệu, giao việc cho agent tìm web khi cần, rồi trả lời kèm nguồn.

🌐 **Demo**: [https://uniadmission.me](https://uniadmission.me)

## 🧩 Hệ thống agent

```
Câu hỏi ──► Agent điều phối ◄──────────────┐
              │  tự chọn tool, xem kết quả,│ kết quả
              │  tra tiếp nếu chưa đủ      │
              ├─► lookup_universities ─────┤  trọn mục thông tin của các trường
              ├─► find_majors ─────────────┤  lọc điểm chuẩn theo ngành, năm, khoảng điểm
              ├─► find_tuition ────────────┤  lọc học phí theo ngành, mức tiền mỗi năm
              ├─► search_universities ─────┤  tìm lai: từ khoá + ngữ nghĩa (pgvector)
              └─► research_web ──► Agent tìm web ◄─┐
                                     ├─► search_web┤  Brave Search, xếp hạng lại
                                     └─► read_page ┘  đọc trang web, file PDF
```

- **Agent điều phối** (`agents/orchestrator.py`) nói chuyện với người dùng. Mỗi lượt nó gọi một hoặc nhiều tool cùng lúc, đọc kết quả rồi quyết định tra tiếp hay trả lời. Câu hỏi thiếu thông tin quan trọng (chưa rõ trường nào, nhờ chọn trường mà chưa có điểm...) thì nó hỏi lại người dùng; câu hỏi lại là một câu trả lời bình thường, lượt sau agent đọc tiếp từ lịch sử hội thoại.
- **Agent tìm web** (`agents/web_researcher.py`) nhận nhiệm vụ từ agent điều phối, tự tìm, chọn trang để đọc, đổi từ khoá, rồi báo cáo lại kèm URL. Người dùng không phải bật tắt gì: agent điều phối tự quyết định khi nào cần tìm web, agent tìm web tự quyết định tìm thế nào (từ khoá, ưu tiên trang chính thức, giới hạn thời gian đăng). Cần có `BRAVE_API_KEY`.
- Cả hai dùng chung một vòng lặp trong `agents/base.py`, có giới hạn số lượt, thời gian và số trang web.
- Giao diện hiện từng bước agent đang làm; các bước và nguồn được lưu cùng câu trả lời.
- Kho dữ liệu gồm 382 trường: các trường đại học cả nước, cùng cao đẳng, trung cấp ở Hà Nội. Điểm chuẩn, tuyển sinh có đến 2026 (một số trường đã có thông tin 2027); học phí 2026-2027 theo từng ngành có ở 122 trường. Agent biết năm của từng mục, nên chỉ tìm thêm trên web khi số liệu trong kho đã cũ. Lọc được theo tỉnh, dùng tên tỉnh cũ hay mới đều được.

### Thêm tool

Tạo một class kế thừa `Tool` (`tools/base.py`): tên class là tên tool, docstring là mô tả, field là tham số, `run()` trả về văn bản cho model. Thêm class vào `UNIVERSITY_TOOLS` hoặc `WEB_TOOLS` thì cả agent lẫn MCP server đều có tool đó.

### MCP server

Các tool cũng dùng được từ ứng dụng hỗ trợ MCP (Claude Desktop, IDE...) qua stdio, ví dụ:

```json
{
  "mcpServers": {
    "uniadmission": {
      "command": "make",
      "args": ["-s", "-C", "/đường/dẫn/UniAdmission-ChatBot", "mcp"]
    }
  }
}
```

Cần bật database trước bằng `make db`. Agent trong web app gọi tool trực tiếp, không qua MCP.

### Model

| Trên giao diện | Model | Key trong `.env` |
|---|---|---|
| GPT-6 Luna | `gpt-6-luna` | `OPENAI_API_KEY` |
| DeepSeek V4.1 Flash (OpenRouter) | `deepseek/deepseek-v4.1-flash-1214` | `OPENROUTER_API_KEY` |
| DeepSeek V4.1 Flash | `deepseek-flash` (DeepSeek-V4.1-Flash-1214) | `DEEPSEEK_API_KEY` |

Người dùng chọn model bằng nút cạnh ô nhập câu hỏi; chỉ model có key mới hiện ra. Model đang chọn bị lỗi trước khi trả lời thì tự chuyển sang model có key kế tiếp; tin nhắn lưu lại đúng model đã trả lời. Sửa danh sách model trong `uniadmission/llm/providers.py`.

Ngoài ra mỗi người dùng tự kết nối được [máy chủ mô hình](#️-máy-chủ-mô-hình) của mình. Mọi model đều chạy cùng một agent, cùng prompt và công cụ.

File PDF scan được DeepSeek V4.1 Flash đọc từ ảnh, dù người dùng chọn model nào: gọi OpenRouter trước, lỗi thì gọi thẳng DeepSeek, không có cả hai key thì bỏ qua. Mỗi file chỉ đọc 8 trang đầu và được lưu lại trong bảng `pdf_texts` nên chỉ trả tiền một lần.

## 🚀 Cài đặt

Cần Python 3.12+, Docker và `make`.

```bash
git clone https://github.com/photienanh/UniAdmission-ChatBot.git
cd UniAdmission-ChatBot

make db               # tạo .venv, .env, sinh mật khẩu và bật PostgreSQL
# điền ít nhất một API key LLM vào .env, thêm BRAVE_API_KEY nếu muốn tìm trên web
make import           # nạp dữ liệu các trường vào pgvector
make run              # http://localhost:8000
```

> Thư mục `data/` không nằm trên GitHub. Xin bản dữ liệu từ nhóm phát triển rồi đặt vào `data/universities/` trước khi chạy `make import` và `make test`.

PostgreSQL mở ở cổng **5433** (chỉ localhost) để không đụng PostgreSQL khác trên máy; đổi bằng `POSTGRES_PORT`. Gõ `make` để xem mọi lệnh.

### Nâng cấp từ bản dùng SQLite

```bash
make migrate-sqlite SQLITE=app/instance/chatbot.db
```

Lệnh này chép người dùng (giữ nguyên mật khẩu) và lịch sử chat; file SQLite chỉ được đọc, chạy lại không tạo bản ghi trùng.

## 📁 Cấu trúc thư mục

```
uniadmission/
├── agents/        base (vòng lặp agent), orchestrator, web_researcher, prompts
├── tools/         base (khung tool), universities (kho dữ liệu), web (Brave), pdf, schools (nhận diện tên trường)
├── mcp_server.py  mở các tool cho ứng dụng ngoài qua MCP
├── rag/           text (làm sạch, tách từ), chunking (cắt đoạn), search (tìm kiếm lai)
├── llm/           providers (GPT, DeepSeek, OpenRouter và dự phòng), embeddings (multilingual-e5-small)
├── services/      chat (chạy agent và phát sự kiện), model_servers (máy chủ mô hình của người dùng)
├── database/      connection, models, migrations/*.sql, repositories/
├── api/           ứng dụng FastAPI: main, routes/, schemas, deps
├── web/           giao diện: templates/, static/{css,js,img}
├── core/          config (.env), security (JWT, mật khẩu), net (chặn gọi vào mạng nội bộ), types
└── cli/           import_universities, migrate_sqlite
data/
├── universities/  cả nước: scores.json (điểm chuẩn mới nhất), admissions.json (tuyển sinh, học phí từng ngành);
│                  Hà Nội 08/2025: universities.json (từ raw.json), tuition.json (học phí dạng số), extra.json (trường bổ sung);
│                  aliases.json (tên gọi khác)
└── school_domains/ danh sách tên miền các trường và notebook sinh ra nó (không còn dùng trong ứng dụng)
scripts/           crawl và định dạng dữ liệu các trường
kaggle/            notebook chạy Qwen3-8B đã fine-tune bằng vLLM và mở ra ngoài qua ngrok
colab/             như trên, cho Google Colab (một T4), chỉ để thử nghiệm
finetune/          tạo dữ liệu, chấm điểm và notebook fine-tune Qwen
tests/
```

## 🖥️ Máy chủ mô hình

Bấm nút chọn mô hình → dán địa chỉ API vào ô **Kết nối máy chủ mô hình** (thêm API key nếu có). UniAdmission tự lấy tên các model và hiện trạng thái: 🟢 đang hoạt động, 🔴 không hoạt động. Chỉ chat được khi chấm xanh.

- UniAdmission luôn là bên gọi đi; máy chủ không cần biết gì về UniAdmission.
- Trạng thái được kiểm tra lại mỗi 15 giây khi trang đang mở, và ngay trước mỗi câu hỏi. Không ping khi không ai mở trang, để không tốn hạn mức 20.000 request mỗi tháng của ngrok miễn phí.
- Máy chủ là của riêng từng tài khoản. API key lưu trong database và không gửi về trình duyệt.
- Máy chủ lỗi thì báo lỗi, không tự chuyển sang model API: người dùng đã chọn nơi nhận hội thoại của mình.

### Quy chuẩn kết nối

| Yêu cầu | Chi tiết |
|---|---|
| `GET {địa chỉ}/models` | Trả `{"data": [{"id": "tên model", "max_model_len": 16384}]}` trong 6 giây. Vừa để lấy tên model, vừa để kiểm tra còn sống |
| `POST {địa chỉ}/chat/completions` | Kiểu OpenAI, hỗ trợ `stream: true`, `tools` và `tool_choice` (`auto`, `none`) |
| Gọi tool | **Bắt buộc**, vì agent tra cứu bằng tool |
| Context | Ít nhất 8.192 token, nên từ 16.384. Lấy từ `max_model_len` (vLLM, SGLang) hoặc `meta.n_ctx` (llama.cpp); không có thì coi là 16.384 |
| Xác thực | Không bắt buộc. Có thì dùng `Authorization: Bearer <key>` |
| Trường ngoài chuẩn | Phải bỏ qua hoặc hiểu `chat_template_kwargs` và `reasoning_effort: "none"` (UniAdmission gửi để tắt suy nghĩ) |

Địa chỉ nhận cả `https://host`, `https://host/v1` và đường dẫn đầy đủ tới một endpoint.

### Giữ vừa context

Model nhỏ chạy cùng agent với model API, chỉ khác là agent phải tính chỗ (`agents/base.py`, `agents/history.py`, `tools/excerpt.py`):

- **Đếm token:** lượt đầu ước lượng, các lượt sau dùng số `usage` mà máy chủ báo về. Luôn chừa ít nhất 1/8 context cho câu trả lời; gần hết chỗ thì trả lời luôn thay vì tra tiếp.
- **Kết quả tra cứu:** mỗi lượt dùng tối đa 60% chỗ còn lại, chia cho các tool và các trường. Mục quá dài thì giữ phần đầu và những dòng hợp với câu hỏi (kèm tên cột của bảng); agent gọi lại với `focus` để xem phần khác.
- **Lịch sử:** tối đa 1/4 chỗ. Khi đầy thì bỏ một nửa cũ nhất cùng lúc để prefix cache còn dùng được, những điều người dùng đã nói được nhắc lại ngắn gọn.
- **Dữ liệu đã tra:** nguồn của 2 câu trả lời gần nhất được gửi kèm câu hỏi, tối đa 1/5 chỗ, để câu hỏi nối tiếp không phải tra lại. Các bảng số liệu phải còn đủ mới được gửi; thiếu dòng hay thiếu trường thì agent tra lại, vì bảng thiếu làm model kết luận sai cao nhất, thấp nhất.
- **So sánh nhiều trường:** số dòng của bảng điểm chuẩn, học phí được chia đều cho các trường được hỏi.
- **Tìm web:** 1 nhiệm vụ, 3 lượt, 3 trang mỗi câu hỏi (model API: 3, 5, 5).

| Phần mềm | Cách chạy |
|---|---|
| vLLM | `vllm serve MODEL --enable-auto-tool-choice --tool-call-parser hermes` (parser tuỳ model) |
| llama.cpp | `llama-server -m model.gguf --jinja -c 16384` |
| Ollama | `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`. Bắt buộc đặt: máy dưới 24 GB VRAM mặc định chỉ có 4K, phần thừa bị cắt mà không báo lỗi |

**Máy chủ ở localhost hoặc mạng LAN** bị chặn theo mặc định, vì trên server công khai thì ai có tài khoản cũng gọi được vào mạng nội bộ của server. Nếu tự chạy UniAdmission trên máy mình, đặt `ALLOW_PRIVATE_MODEL_SERVERS=true` trong `.env`.

### Chạy Qwen3-8B trên Kaggle

1. Mở `kaggle/kaggle_deploy.ipynb` trên Kaggle, chọn **GPU T4 x2** và bật Internet.
2. Add Input → Output của notebook train (xem mục dưới). Chưa có bản fine-tune thì đặt `USE_LORA = False` để chạy bản gốc.
3. Thêm secret `NGROK_KEY` ([authtoken ngrok](https://dashboard.ngrok.com)) và `MODEL_API_KEY` (chuỗi bí mật tự đặt).
4. Run All, đợi khoảng 15 phút, dán địa chỉ và key ở cell cuối vào UniAdmission, rồi chọn model `Qwen3-8B-LoRA`.

Notebook trộn LoRA vào model gốc trước khi chạy vì để riêng thì chậm hơn khoảng 40%. Mỗi lần chỉ có một model: muốn chạy bản gốc thì đặt `USE_LORA = False`.

Tài khoản ngrok miễn phí có một tên miền cố định, nên những lần sau chỉ cần chạy lại notebook. Lý do của từng cấu hình vLLM ghi trong notebook.

### Fine-tune Qwen3-8B

Mục tiêu là dạy model gọi đúng tool, đọc đúng kết quả và biết hỏi lại, không phải dạy số liệu. Mọi bước đều chạy qua đúng agent của ứng dụng, với context 16K như lúc dùng thật:

1. **Tạo dữ liệu:** `.venv/bin/python -m finetune.generate --conversations 20 --budget 0.2`. DeepSeek viết câu hỏi rồi tự trả lời bằng các tool; mẫu có số không rõ nguồn, tự thêm trường hay bộ lọc thì bị loại. Đọc lại `finetune/data/review.md`, ổn thì tăng hai con số để chạy tiếp.
2. **Train:** đưa `finetune/data/train.jsonl` lên Kaggle, chạy `finetune/finetune_qwen3_8b.ipynb` (QLoRA, 2 GPU T4).
3. **Chấm:** `.venv/bin/python -m finetune.evaluate --url https://xxx/v1 --model TÊN` với 50 câu có đáp án, cho cả bản gốc lẫn bản đã train.

Sửa prompt hoặc tool sau khi tạo dữ liệu thì phải tạo lại, `generate.py` tự loại các mẫu của phiên bản cũ.

### Chạy Qwen3-4B trên Google Colab

Mở `colab/colab_deploy.ipynb` trên Colab, chọn **T4 GPU**, thêm `NGROK_KEY` và `MODEL_API_KEY` vào Secrets rồi Run all. Colab chỉ có một T4 nên bản này không hỗ trợ LoRA.

> ⚠️ [Quy định của Colab](https://research.google.com/colaboratory/faq.html) hạn chế dùng máy của họ làm dịch vụ web, tài khoản miễn phí có thể bị ngắt bất cứ lúc nào. Chỉ dùng để thử nghiệm ngắn. Không chạy cùng lúc với bản Kaggle nếu dùng chung tài khoản ngrok miễn phí.

## 🔧 Cập nhật dữ liệu

**Các trường cả nước** – chạy lại sau khi các trường công bố điểm chuẩn (khoảng tháng 8) và khi có đề án tuyển sinh mới:

```bash
.venv/bin/python -m scripts.crawl_scores       # → scores.json, khoảng 10 phút
.venv/bin/python -m scripts.crawl_admissions   # → admissions.json, khoảng 20 phút
# sửa SCORES_DATE và LATEST_SCORE_YEAR trong uniadmission/tools/universities.py
make import                                    # lần đầu khoảng 10 phút để tính embedding, lần sau chỉ tính đoạn mới
```

Thêm `--cache THƯ_MỤC` để giữ các trang đã tải. Nguồn là diemthi.tuyensinh247.com, học phí từng ngành do trang này quy ra mỗi năm. Trường đã có trong `universities.json` thì dùng bản mới cho tuyển sinh và học phí, trừ khi bản mới ghi số liệu cũ hơn.

**Dữ liệu cũ của các trường ở Hà Nội** – `scripts/crawl_universities.py` rồi `scripts/format_universities.py` (cần `pip install selenium crawl4ai`), sau đó sửa `DATA_DATE`.

**Học phí dạng số của dữ liệu cũ** – `data/universities/tuition.json`, chỉ dùng cho trường chưa có học phí từng ngành trong `admissions.json`, chép tay từ mục học phí của `universities.json` vì nguồn viết mỗi trường một kiểu. Mỗi dòng gồm `program`, `unit` (năm, học kỳ, tháng, tín chỉ, khoá), `fee` (đồng, hoặc `[thấp, cao]`; 0 là miễn), và nếu có: `year` (năm bắt đầu năm học), `per_year` (nguồn tự quy ra cả năm), `broad` (mức chung, không kể tên từng ngành), `note`. `make test` kiểm tra mọi số tiền và năm đều có trong nguồn, nên sửa `universities.json` thì phải sửa cả file này.

> ⚠️ Kiểm tra lúc 12/2026: trang nguồn của hai script này (hoctap.coccoc.com) đã mất tên ngành và phần lớn điểm chuẩn, học phí thì chưa cập nhật. Chạy lại sẽ ghi đè dữ liệu tốt hơn đang có.

### Quy trình RAG

- **Nạp** (`make import`): bỏ Markdown và link, cắt đoạn theo từng trường thông tin (phương thức, hồ sơ, đối tượng...), tối đa khoảng 600 ký tự; tách từ đơn và cụm hai từ, có dấu và không dấu; ghi năm mà nội dung nói tới.
- **Tìm** (`search_universities`): agent đưa ra vài cách diễn đạt của cùng một ý; PostgreSQL chấm mỗi đoạn 70% theo từ khoá (từ hiếm nặng hơn) và 30% theo vector, rồi giữ đoạn tốt nhất của mỗi trường.
- **Đo** (`make eval-rag`): 48 câu hỏi trong `tests/rag/queries.json`. Trên dữ liệu 08/2025: 82% trường đúng nằm trong 12 kết quả đầu, 88% với 25. Sau khi thêm dữ liệu 2026: 67% và 76%, phần lớn vì nhãn gắn theo dữ liệu 08/2025 đã cũ (ví dụ trường nay mới nhận IELTS), nên cần gắn nhãn lại trước khi dùng để so sánh. Ba câu hỏi về số tiền học phí được đo thêm với `find_tuition`: tìm được 36/43 trường đúng. Đã thử `multilingual-e5-base`: chậm gấp đôi mà không tốt hơn.

Trường có tên gọi khác chưa được nhận ra thì thêm vào `data/universities/aliases.json` rồi chạy lại `make import`.

## 📖 API

Swagger tại `http://localhost:8000/docs`. Các endpoint chat cần cookie đăng nhập.

| Endpoint | Việc |
|---|---|
| `GET /models` | Các model gọi bằng API key trong `.env` |
| `GET /model-servers` · `POST /model-servers` · `DELETE /model-servers/{id}` | Máy chủ mô hình của người dùng: trạng thái, kết nối, gỡ |
| `GET /` | Trang giới thiệu, không cần đăng nhập |
| `GET /chat` | Trang chat |
| `POST /chat` | Hỏi agent, trả về luồng sự kiện NDJSON |
| `GET /sessions` · `GET /session/{id}/messages` · `DELETE /session/{id}` | Lịch sử |

```json
POST /chat
{
  "text": "Điểm chuẩn ngành CNTT UET 2024?",
  "model_id": "openai:gpt-6-luna",
  "session_id": null
}
```

Mỗi dòng trả về là một sự kiện: `start` (session_id), `step` (việc agent đang làm), `text` (đoạn câu trả lời), `discard` (bỏ phần chữ đã gửi), cuối cùng là `done` (model_id, sources) hoặc `error`.

## 📊 Token đã dùng

```bash
make usage            # 30 ngày gần nhất
make usage DAYS=7
```

Mỗi câu trả lời được lưu kèm số token của từng agent (cột `chat_messages.usage`). Lệnh trên cộng theo model và theo loại câu hỏi (không tra cứu, tra kho dữ liệu, có tìm web), tách riêng phần input đã ăn cache vì giá rẻ hơn. Hội thoại đã xoá không được tính.

## ✅ Test

```bash
make test
```

Test tạo database riêng `uniadmission_test` rồi xoá đi, không gọi LLM hay web.
