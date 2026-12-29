// Hộp thoại nguồn tham khảo của một câu trả lời
import { escapeHtml, safeUrl } from "/static/js/sanitize.js";

const dialog = document.getElementById('sources');
const list = document.getElementById('sources-list');

export function showSources(sources) {
    list.innerHTML = sources.map(({ url, title, description, text }) => `
        <article class="source">
            <a href="${escapeHtml(safeUrl(url))}" target="_blank" rel="noopener noreferrer">${escapeHtml(title || url)}</a>
            <div class="source-url">${escapeHtml(url)}</div>
            ${description ? `<p>${escapeHtml(description)}</p>` : ''}
            ${text ? `<details><summary>Nội dung đầy đủ</summary><pre>${escapeHtml(text)}</pre></details>` : ''}
        </article>`).join('');
    dialog.showModal();
    list.scrollTop = 0;
}

// Bấm ra nền mờ: phần tử nhận sự kiện là chính dialog, bên trong là phần tử con
dialog.addEventListener('click', event => {
    if (event.target === dialog) dialog.close();
});
