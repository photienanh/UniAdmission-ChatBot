// Mọi dữ liệu từ server/web/model phải đi qua các hàm này trước khi gán vào innerHTML

export function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
}

// Link trong câu trả lời mở ở tab mới, không làm mất trang chat.
// Phải đặt sau khi lọc, vì DOMPurify bỏ thuộc tính target
globalThis.DOMPurify?.addHook('afterSanitizeAttributes', node => {
    if (node.tagName !== 'A' || !node.hasAttribute('href')) return;
    node.setAttribute('target', '_blank');
    node.setAttribute('rel', 'noopener noreferrer');
});

export function renderMarkdown(text) {
    // Không tải được thư viện từ CDN thì hiển thị text thường, không hiển thị HTML chưa lọc
    if (typeof marked === 'undefined' || typeof DOMPurify === 'undefined') {
        return escapeHtml(text).replace(/\n/g, '<br>');
    }
    return styleTables(DOMPurify.sanitize(marked.parse(text, { breaks: true, gfm: true })));
}

// Ô chỉ có số (điểm, học phí), trừ cột đầu và năm
const NUMBER_CELL = /(<tr>\s*)?<td( align="\w+")?>(?=(?:<strong>)?(?!(?:19|20)\d\d(?:<|\s*[-–]))\d+(?:[.,]\d+)*(?:\s*[-–]\s*\d+(?:[.,]\d+)*)?(?:<\/strong>)?<\/td>)/g;

// Nhận HTML đã lọc và chỉ chèn thêm chuỗi cố định, nên vẫn an toàn
function styleTables(html) {
    return html
        .replace(/<table>/g, '<div class="table"><table>')
        .replace(/<\/table>/g, '</table></div>')
        .replace(NUMBER_CELL, (cell, first, align = '') => (first ? cell : `<td${align} class="number">`));
}

export function safeUrl(url) {
    return /^https?:\/\//i.test(url ?? '') ? url : '#';
}
