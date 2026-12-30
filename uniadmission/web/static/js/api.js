// Gọi API và trả về JSON. Lỗi được ném ra với câu giải thích của server.
export async function request(url, { method = 'GET', body } = {}) {
    const response = await send(url, { method, body });
    return response.json();
}

// Như request nhưng trả về Response, dùng khi câu trả lời được stream
export async function send(url, { method = 'GET', body, signal } = {}) {
    const response = await fetch(url, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : {},
        body: body && JSON.stringify(body),
        signal,
    });
    if (response.ok) return response;

    // Ở trang tài khoản, 401 nghĩa là sai mật khẩu
    if (response.status === 401 && !document.getElementById('auth-form')) {
        const { pathname } = window.location;
        window.location.href = pathname.startsWith('/chat/') ? `/login?next=${pathname}` : '/login';
    }
    const { detail } = await response.json().catch(() => ({}));
    throw new Error(typeof detail === 'string' ? detail : 'Dữ liệu không hợp lệ');
}
