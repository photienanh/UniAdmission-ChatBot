-- Số token đã dùng cho từng câu trả lời, theo agent; '{}' là các câu có trước khi bắt đầu ghi
ALTER TABLE chat_messages ADD COLUMN usage JSONB NOT NULL DEFAULT '{}';
