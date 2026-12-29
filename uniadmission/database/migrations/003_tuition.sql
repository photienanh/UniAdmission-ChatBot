-- Học phí từng ngành hoặc chương trình, để lọc và so sánh được. Nạp bằng `make import`
CREATE TABLE tuition_fees (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    university_id INTEGER NOT NULL REFERENCES universities (id) ON DELETE CASCADE,
    program       TEXT NOT NULL,
    program_key   TEXT NOT NULL,     -- Chữ thường, không dấu
    broad         BOOLEAN NOT NULL,  -- Mức chung hoặc theo khối, không kể tên từng ngành
    unit          TEXT NOT NULL,
    min_fee       INTEGER NOT NULL,  -- Đồng, theo `unit`; 0 là miễn học phí
    max_fee       INTEGER NOT NULL,
    year          SMALLINT,          -- Năm bắt đầu năm học, NULL nếu nguồn không ghi
    min_per_year  INTEGER NOT NULL,  -- Quy ra đồng mỗi năm để so sánh
    max_per_year  INTEGER NOT NULL,
    estimated     BOOLEAN NOT NULL,  -- Mức mỗi năm là ước tính, nguồn chỉ ghi theo tháng, kỳ, tín chỉ
    note          TEXT NOT NULL
);
CREATE INDEX tuition_fees_university_idx ON tuition_fees (university_id);
