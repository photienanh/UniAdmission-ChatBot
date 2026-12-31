-- Chữ đọc được từ các file PDF scan, để mỗi file chỉ phải trả tiền nhận dạng một lần
CREATE TABLE pdf_texts (
    sha256      TEXT PRIMARY KEY,  -- Của nội dung file: trường thay file mới thì đọc lại
    content     TEXT NOT NULL,
    total_pages INTEGER NOT NULL,  -- Có thể nhiều hơn số trang đã đọc
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
