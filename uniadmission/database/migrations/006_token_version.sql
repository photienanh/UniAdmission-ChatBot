-- Tăng khi đăng xuất, để mọi token đã phát trước đó không dùng được nữa
ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0;
