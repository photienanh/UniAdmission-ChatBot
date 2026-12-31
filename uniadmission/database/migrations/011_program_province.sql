-- Một trường có thể dạy ở nhiều tỉnh, nên nơi học đi theo từng ngành; '' là học ở nơi của trường. Nạp bằng `make import`
ALTER TABLE admission_scores ADD COLUMN province TEXT NOT NULL DEFAULT '';
ALTER TABLE tuition_fees ADD COLUMN province TEXT NOT NULL DEFAULT '';
