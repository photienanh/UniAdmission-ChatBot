-- Các bước agent đã làm để có câu trả lời
ALTER TABLE chat_messages ADD COLUMN steps JSONB NOT NULL DEFAULT '[]';

-- Điểm chuẩn từng ngành theo năm và phương thức, để lọc và so sánh được. Nạp bằng `make import`
CREATE TABLE admission_scores (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities (id) ON DELETE CASCADE,
    major         TEXT NOT NULL,
    major_key     TEXT NOT NULL,  -- Tên ngành chữ thường, không dấu
    subjects      TEXT NOT NULL,  -- Tổ hợp môn, trống nếu nguồn không ghi
    method        TEXT NOT NULL,
    year          SMALLINT NOT NULL,
    score         DOUBLE PRECISION NOT NULL,  -- Theo thang điểm của phương thức đó
    note          TEXT NOT NULL
);
CREATE INDEX admission_scores_year_idx ON admission_scores (year, method, score DESC);
