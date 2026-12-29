// Trang đăng nhập, đăng ký, xoá tài khoản: gửi form tới data-endpoint rồi chuyển trang
import { request } from "/static/js/api.js";

const form = document.getElementById('auth-form');
const message = document.getElementById('form-message');
const submit = form.querySelector('[type=submit]');

function showMessage(text, success = false) {
    message.textContent = text;
    message.classList.toggle('success', success);
    message.hidden = !text;
}

function passwordsMatch() {
    const { password, confirm_password: confirm } = form.elements;
    return !confirm || !confirm.value || confirm.value === password.value;
}

form.addEventListener('input', () => {
    showMessage(passwordsMatch() ? '' : 'Mật khẩu xác nhận không khớp');
});

form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!passwordsMatch()) return;
    const { confirm_password: _, ...body } = Object.fromEntries(new FormData(form));
    submit.disabled = true;
    try {
        const { detail, next } = await request(form.dataset.endpoint, { method: 'POST', body });
        showMessage(detail, true);
        setTimeout(() => { window.location.href = next; }, 1000);
    } catch (error) {
        showMessage(error instanceof TypeError ? 'Không kết nối được, vui lòng thử lại.' : error.message);
        submit.disabled = false;
    }
});

for (const button of form.querySelectorAll('.password-toggle')) {
    button.addEventListener('mousedown', event => event.preventDefault()); // Ô nhập không mất focus
    button.addEventListener('click', () => {
        const input = button.previousElementSibling;
        const show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        button.ariaLabel = show ? 'Ẩn mật khẩu' : 'Hiện mật khẩu';
        button.firstElementChild.className = `fas fa-eye${show ? '-slash' : ''}`;
    });
}
