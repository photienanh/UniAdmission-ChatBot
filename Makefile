.DEFAULT_GOAL := help
.PHONY: help run dev db env stop import migrate-sqlite mcp test eval-rag usage backup

PYTHON   ?= python3
BIN      := .venv/bin
APP_HOST ?= $(or $(shell sed -n 's/^APP_HOST=//p' .env 2>/dev/null),127.0.0.1)
APP_PORT ?= $(or $(shell sed -n 's/^APP_PORT=//p' .env 2>/dev/null),8000)
UVICORN  := $(BIN)/uvicorn uniadmission.api.main:app --host $(APP_HOST) --port $(APP_PORT)
SQLITE   ?= app/instance/chatbot.db

help: ## Liệt kê các lệnh
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-15s %s\n", $$1, $$2}'

run: db ## Chạy toàn bộ hệ thống (database + web app)
	@echo "→ http://localhost:$(APP_PORT)  (Ctrl+C để dừng)"
	@exec $(UVICORN)

dev: db ## Như run, tự nạp lại khi sửa code
	@exec $(UVICORN) --reload --reload-dir uniadmission

db: env .venv/.installed ## Chỉ bật database và đợi sẵn sàng
	@docker compose up -d --wait db

stop: ## Dừng database (giữ nguyên dữ liệu)
	@docker compose stop

import: db ## Nạp dữ liệu các trường vào pgvector
	@$(BIN)/python -m uniadmission.cli.import_universities

migrate-sqlite: db ## Chuyển dữ liệu từ SQLite cũ: make migrate-sqlite SQLITE=đường/dẫn.db
	@$(BIN)/python -m uniadmission.cli.migrate_sqlite "$(SQLITE)"

mcp: ## Chạy MCP server qua stdio (cần bật database trước bằng make db)
	@exec $(BIN)/python -m uniadmission.mcp_server

test: db ## Chạy test
	@$(BIN)/python -m pytest -q

eval-rag: db ## Đo chất lượng tìm kiếm trên kho dữ liệu
	@$(BIN)/python -m tests.rag.evaluate

usage: db ## Xem số token và tiền đã dùng: make usage DAYS=7
	@$(BIN)/python -m uniadmission.cli.usage --days $(or $(DAYS),30)

backup: db ## Sao lưu database vào data/backups/
	@mkdir -p data/backups
	@f=data/backups/db_$$(date +%Y%m%d_%H%M%S).dump; \
	if docker compose exec -T db sh -c 'pg_dump -U "$$POSTGRES_USER" -Fc "$$POSTGRES_DB"' > $$f; \
	then echo "Đã lưu $$f"; else echo "Sao lưu thất bại"; rm -f $$f; exit 1; fi

# Tạo .env nếu chưa có và tự sinh các giá trị bí mật còn trống
env:
	@if [ ! -f .env ]; then cp .env.example .env && chmod 600 .env && echo "Đã tạo .env, hãy điền API key"; fi
	@for name in POSTGRES_PASSWORD JWT_SECRET_KEY; do \
	  if ! grep -q "^$$name=." .env; then \
	    value=$$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n'); \
	    if grep -q "^$$name=" .env; then sed -i "s/^$$name=.*/$$name=$$value/" .env; \
	    else printf '\n%s=%s\n' "$$name" "$$value" >> .env; fi; \
	    echo "Đã sinh $$name trong .env"; \
	  fi; \
	done

.venv/.installed: requirements.txt
	@test -x $(BIN)/python || $(PYTHON) -m venv .venv
	@mkdir -p .venv/tmp  # /tmp có thể quá nhỏ để giải nén torch
	TMPDIR=$(CURDIR)/.venv/tmp $(BIN)/python -m pip install -q -r requirements.txt
	@touch $@
