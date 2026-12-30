// Ngăn kéo nguồn tham khảo của một câu trả lời
import { escapeHtml, safeUrl } from "/static/js/sanitize.js";

const dialog = document.getElementById('sources');
const list = document.getElementById('sources-list');
const phone = window.matchMedia('(max-width: 768px)');

export function showSources(sources) {
    list.innerHTML = sources.map(({ url, title, description, text }) => `
        <article class="source">
            <a href="${escapeHtml(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(title || url)}</a>
            <div class="source-url">${escapeHtml(url)}</div>
            ${description ? `<p>${escapeHtml(description)}</p>` : ''}
            ${text ? `<details><summary>Nội dung đầy đủ</summary><pre>${escapeHtml(text)}</pre></details>` : ''}
        </article>`).join('');
    // Máy tính: ngăn kéo nằm cạnh khung chat, vẫn đọc và cuộn được câu trả lời. Điện thoại: phủ lên trên
    dialog.close();
    if (phone.matches) dialog.showModal();
    else dialog.show();
    list.scrollTop = 0;
}

export function closeSources() {
    dialog.close();
}

// Bấm ra nền mờ: phần tử nhận sự kiện là chính dialog, bên trong là phần tử con
dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
});

// Chỉ showModal() mới tự đóng bằng Esc
document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('dialog:modal')) dialog.close();
});
