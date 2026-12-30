-- "Alice" và "alice" là cùng một tài khoản: điện thoại hay tự viết hoa chữ đầu
CREATE UNIQUE INDEX users_username_lower_idx ON users (lower(username));
CREATE UNIQUE INDEX users_email_lower_idx ON users (lower(email));
