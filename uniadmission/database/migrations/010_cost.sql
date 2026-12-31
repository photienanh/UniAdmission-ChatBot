-- Tiền API của câu trả lời, chốt theo giá lúc gọi; NULL là không rõ giá, ví dụ model trên máy chủ của người dùng
ALTER TABLE chat_messages ADD COLUMN cost_usd NUMERIC(12, 6);
