-- Máy chủ mô hình (API kiểu OpenAI) mà từng người dùng tự kết nối
CREATE TABLE model_servers (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    url        TEXT NOT NULL,
    api_key    TEXT NOT NULL,   -- Trống nếu máy chủ không cần
    models     JSONB NOT NULL,  -- [{"name", "context"}] ở lần kết nối gần nhất, để vẫn hiện được khi máy chủ tắt
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, url)
);
