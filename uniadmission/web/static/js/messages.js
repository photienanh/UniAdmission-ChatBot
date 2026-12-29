// Khung tin nhắn: hiển thị, sao chép và mở nguồn tham khảo
import { renderSteps } from "/static/js/agent.js";
import { escapeHtml, renderMarkdown } from "/static/js/sanitize.js";
import { showSources } from "/static/js/sources.js";

const ENDINGS = { length: 'Câu trả lời dài quá giới hạn nên bị ngắt ở đây.', stopped: 'Đã dừng trả lời.' };

const container = document.getElementById('messages');
const scroller = document.getElementById('chat-scroll');

export function scrollToEnd() {
    scroller.scrollTop = scroller.scrollHeight;
}

export function clearMessages() {
    container.replaceChildren();
}

// `pending`: tin nhắn của bot đang được viết, hiện dấu chờ cho tới khi có chữ
export function addMessage({ role, text = '', sources = [], steps = [], ended = '', pending = false }) {
    const element = document.createElement('article');
    element.className = `message ${role}`;
    element.classList.toggle('pending', pending);
    element.innerHTML = `
        <div class="steps"></div>
        <div class="message-text">${role === 'bot' ? renderMarkdown(text) : escapeHtml(text)}</div>
        <div class="typing"><span></span><span></span><span></span></div>
        <div class="message-actions">
            <button class="icon-button copy" title="Sao chép" aria-label="Sao chép"><i class="fas fa-copy"></i></button>
        </div>`;
    element.querySelector('.copy').addEventListener('click', event => copy(element, event.currentTarget));
    renderSteps(element.querySelector('.steps'), steps);
    addSources(element, sources);
    markEnded(element, ended);
    container.append(element);
    scrollToEnd();
    return element;
}

// Câu trả lời dừng sớm: ghi lý do, và cho viết tiếp nếu là tin nhắn cuối
export function markEnded(element, ended) {
    if (!ENDINGS[ended]) return;
    const note = document.createElement('div');
    note.className = 'ended';
    note.innerHTML = `<span>${ENDINGS[ended]}</span> <button class="continue">Viết tiếp</button>`;
    note.querySelector('button').addEventListener('click', () => {
        element.dispatchEvent(new CustomEvent('continue', { bubbles: true }));
    });
    element.querySelector('.message-text').after(note);
}

export function addSources(element, sources) {
    if (!sources?.length) return;
    const button = document.createElement('button');
    button.className = 'sources-button';
    button.innerHTML = `<i class="fas fa-link"></i> Nguồn (${sources.length})`;
    button.addEventListener('click', () => showSources(sources));
    element.querySelector('.message-actions').prepend(button);
}

async function copy(element, button) {
    const done = await copyText(element.querySelector('.message-text').innerText.trim());
    const icon = button.firstElementChild;
    icon.className = done ? 'fas fa-check' : 'fas fa-times';
    setTimeout(() => { icon.className = 'fas fa-copy'; }, 2000);
}

async function copyText(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch {
        // Trình duyệt chỉ cho dùng clipboard trên HTTPS và localhost
        const area = document.createElement('textarea');
        area.value = text;
        area.style.position = 'fixed';
        document.body.append(area);
        area.select();
        const done = document.execCommand('copy');
        area.remove();
        return done;
    }
}
