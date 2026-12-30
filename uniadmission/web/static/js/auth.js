// Trang đăng nhập, đăng ký, xoá tài khoản: gửi form tới data-endpoint rồi chuyển trang
import { request } from "/static/js/api.js";

const form = document.getElementById('auth-form');
const message = document.getElementById('form-message');
const submit = form.querySelector('[type=submit]');
const owl = document.getElementById('owl');
// Đăng nhập xong thì về đúng cuộc trò chuyện đang mở dở. Chỉ nhận đúng dạng này để link lạ không dẫn sang trang khác
const wanted = new URLSearchParams(window.location.search).get('next');
const returnTo = form.dataset.endpoint === '/api/auth/login' && /^\/chat\/[0-9a-f-]{36}$/.test(wanted ?? '') ? wanted : null;
const restingMood = owl.dataset.mood;

function setMood(mood, move = '') {
    owl.dataset.mood = mood;
    owl.classList.remove('hop', 'shake');
    if (!move) return;
    owl.offsetWidth; // Để chuyển động chạy lại từ đầu
    owl.classList.add(move);
}

// Con cú che mắt khi đang ở ô mật khẩu bị ẩn; ngừng gõ một lúc thì hé cánh nhìn trộm rồi che lại
let peeking;
function watchField() {
    clearTimeout(peeking);
    if (submit.disabled) return;
    const field = document.activeElement;
    if (field?.type === 'password' && form.contains(field)) hideEyes();
    else setMood(restingMood);
}

function hideEyes() {
    setMood('hide');
    peeking = setTimeout(() => {
        setMood('peek');
        peeking = setTimeout(hideEyes, 1500);
    }, 1300);
}

form.addEventListener('focusin', watchField);
form.addEventListener('focusout', () => setTimeout(watchField));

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
    watchField();
});

form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!passwordsMatch()) return;
    const { confirm_password: _, ...body } = Object.fromEntries(new FormData(form));
    submit.disabled = true;
    clearTimeout(peeking);
    try {
        const { detail, next } = await request(form.dataset.endpoint, { method: 'POST', body });
        showMessage(detail, true);
        setMood(form.dataset.endpoint.endsWith('delete_account') ? 'sleepy' : 'cheer', 'hop');
        setTimeout(() => { window.location.href = returnTo ?? next; }, 1000);
    } catch (error) {
        showMessage(error instanceof TypeError ? 'Không kết nối được, vui lòng thử lại.' : error.message);
        submit.disabled = false;
        setMood('sleepy', 'shake');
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
        watchField();
    });
}
