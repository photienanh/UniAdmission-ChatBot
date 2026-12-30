// Hộp hỏi lại và báo lỗi của app, thay cho confirm() và alert() của trình duyệt
function open(text, buttons) {
    const dialog = document.createElement('dialog');
    dialog.className = 'ask';
    dialog.innerHTML = `<img src="/static/img/owl-sleepy.webp" alt=""><p></p><form method="dialog"><div>${buttons}</div></form>`;
    dialog.querySelector('p').textContent = text;
    dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
    document.body.append(dialog);
    dialog.showModal();
    return new Promise(resolve => dialog.addEventListener('close', () => {
        dialog.remove();
        resolve(dialog.returnValue === 'yes');
    }));
}

// Trả về true nếu người dùng đồng ý; bấm ra ngoài hoặc Esc là không
export function ask(text, action) {
    return open(text, `<button class="button secondary" value="no">Giữ lại</button><button class="button danger" value="yes">${action}</button>`);
}

export function tell(text) {
    return open(text, '<button class="button" value="no">Đã hiểu</button>');
}
