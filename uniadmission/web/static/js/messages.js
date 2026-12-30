// Khung tin nhắn: hiển thị, sao chép và mở nguồn tham khảo
import { renderSteps } from "/static/js/agent.js";
import { escapeHtml, renderMarkdown } from "/static/js/sanitize.js";
import { showSources } from "/static/js/sources.js";

const ENDINGS = { length: 'Câu trả lời dài quá giới hạn nên bị ngắt ở đây.', stopped: 'Đã dừng trả lời.' };

const svg = path => `<svg width="17" height="17" viewBox="0 0 18 18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
const COPY = svg('<rect x="6" y="6" width="9" height="9" rx="2"/><path d="M12 3H5a2 2 0 0 0-2 2v7"/>');
const COPIED = svg('<path d="M3.500 9.500l3.500 3.500 7.500-8"/>');
const COPY_FAILED = svg('<path d="M4.500 4.500l9 9M13.500 4.500l-9 9"/>');
const LINK = svg('<path d="M7.300 10.700l3.400-3.400M7.900 5.100L9 4a3.600 3.600 0 0 1 5.100 5.100L13 10.200M10.100 12.900L9 14a3.600 3.600 0 0 1-5.100-5.100L5 7.800"/>');

const container = document.getElementById('messages');
const scroller = document.getElementById('chat-scroll');

// Người dùng lướt lên thì thôi bám theo cuối, lướt về lại cuối thì bám tiếp.
// Nghe thẳng thao tác lướt: nếu chỉ so vị trí cuộn thì chữ mới có thể kéo xuống trước khi kịp nhận ra
let following = true;
let lastTop = 0;
let touchY = 0;
const release = () => { following = false; };

scroller.addEventListener('wheel', event => { if (event.deltaY < 0) release(); }, { passive: true });
scroller.addEventListener('touchstart', event => { touchY = event.touches[0].clientY; }, { passive: true });
scroller.addEventListener('touchmove', event => {
    if (event.touches[0].clientY > touchY) release();
    touchY = event.touches[0].clientY;
}, { passive: true });
scroller.addEventListener('keydown', event => {
    if (['ArrowUp', 'PageUp', 'Home'].includes(event.key)) release();
});
scroller.addEventListener('scroll', () => {
    const top = scroller.scrollTop;
    const left = scroller.scrollHeight - scroller.clientHeight - top;
    if (top < lastTop && left >= 1) release(); // Kéo thanh cuộn
    else if (top > lastTop && left < 40) following = true;
    lastTop = top;
}, { passive: true });

export function scrollToEnd() {
    following = true;
    scroller.scrollTop = scroller.scrollHeight;
    lastTop = scroller.scrollTop; // Để sự kiện scroll do chính mình gây ra không bị coi là người dùng lướt
}

// Dùng khi câu trả lời đang dài ra
export function followEnd() {
    if (following) scrollToEnd();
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
            <button class="icon-button copy" title="Sao chép" aria-label="Sao chép">${COPY}</button>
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

function hostOf(url) {
    try {
        return new URL(url).hostname.replace(/^www\./, '') || 'Nguồn';
    } catch {
        return 'Nguồn';
    }
}

export function addSources(element, sources) {
    if (!sources?.length) return;
    const button = document.createElement('button');
    button.className = 'sources-button';
    const more = sources.length > 1 ? ` +${sources.length - 1}` : '';
    button.title = `Nguồn tham khảo (${sources.length})`;
    button.innerHTML = `${LINK}${escapeHtml(hostOf(sources[0].url))}${more}`;
    button.addEventListener('click', () => showSources(sources));
    element.querySelector('.message-actions').prepend(button);
}

async function copy(element, button) {
    const done = await copyText(element.querySelector('.message-text').innerText.trim());
    button.innerHTML = done ? COPIED : COPY_FAILED;
    setTimeout(() => { button.innerHTML = COPY; }, 2000);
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
