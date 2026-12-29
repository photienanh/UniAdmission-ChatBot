-- Kho dữ liệu mở rộng ra cả nước nên cần lọc theo nơi học. Tên tỉnh theo đơn vị hành chính từ 07/2025
ALTER TABLE universities ADD COLUMN provinces TEXT[] NOT NULL DEFAULT '{}';
