CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE users (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    role          TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    username      TEXT NOT NULL UNIQUE,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name     TEXT NOT NULL
);

CREATE TABLE chat_sessions (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX chat_sessions_user_idx ON chat_sessions (user_id, updated_at DESC);

CREATE TABLE chat_messages (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES chat_sessions (id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'bot')),
    text       TEXT NOT NULL,
    model_id   TEXT NOT NULL,
    sources    JSONB NOT NULL DEFAULT '[]',
    params     JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX chat_messages_session_idx ON chat_messages (session_id, created_at);

-- Kho tri thức: nạp bằng `make import`
CREATE TABLE universities (
    id      INTEGER PRIMARY KEY,
    code    TEXT NOT NULL,
    acronym TEXT NOT NULL,
    name    TEXT NOT NULL,
    aliases TEXT[] NOT NULL DEFAULT '{}'
);

-- Toàn văn từng mục. Một mục có thể có nhiều bản lấy ở các thời điểm khác nhau (điểm chuẩn từng năm)
CREATE TABLE university_sections (
    id            INTEGER PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities (id) ON DELETE CASCADE,
    section       TEXT NOT NULL CHECK (section IN ('thong_tin_chung', 'hoc_phi', 'diem_chuan', 'tuyen_sinh')),
    content       TEXT NOT NULL,
    collected     DATE NOT NULL,
    year          SMALLINT,  -- Năm mà số liệu nói tới, NULL nếu nguồn không ghi
    url           TEXT NOT NULL,
    UNIQUE (university_id, section, collected)
);

-- Các đoạn nhỏ của bản mới nhất từng mục, để tìm trên mọi trường bằng từ khoá (terms) và ngữ nghĩa (embedding).
-- Chỉ vài nghìn dòng nên quét tuần tự vừa nhanh vừa chính xác, không cần index.
CREATE TABLE university_chunks (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    section_id INTEGER NOT NULL REFERENCES university_sections (id) ON DELETE CASCADE,
    topics     TEXT[] NOT NULL,
    label      TEXT NOT NULL,
    content    TEXT NOT NULL,
    terms      TEXT[] NOT NULL,
    embedding  VECTOR(384) NOT NULL
);
