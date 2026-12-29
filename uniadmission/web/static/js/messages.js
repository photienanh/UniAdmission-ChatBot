// Khung tin nhắn: hiển thị, sao chép và mở nguồn tham khảo
import { renderSteps } from "/static/js/agent.js";
import { escapeHtml, renderMarkdown } from "/static/js/sanitize.js";
import { showSources } from "/static/js/sources.js";

const container = document.getElementById('messages');
const scroller = document.getElementById('chat-scroll');

export function scrollToEnd() {
    scroller.scrollTop = scroller.scrollHeight;
}

export function clearMessages() {
    container.replaceChildren();
}

// `pending`: tin nhắn của bot đang được viết, hiện dấu chờ cho tới khi có chữ
export function addMessage({ role, text = '', sources = [], steps = [], pending = false }) {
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
    container.append(element);
    scrollToEnd();
    return element;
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
