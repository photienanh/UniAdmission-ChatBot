// Nhận sự kiện của agent từ POST /chat và hiển thị: các bước đang làm, rồi câu trả lời chạy chữ dần
import { escapeHtml, renderMarkdown } from "/static/js/sanitize.js";

const MAX_CHARS_PER_SECOND = 300;
const STEP_ICONS = { running: 'fa-spinner fa-spin', done: 'fa-check', error: 'fa-xmark' };

// Gọi onEvent cho từng sự kiện; mỗi dòng của response là một JSON
export async function readEvents(response, onEvent) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = '';
    while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        pending += decoder.decode(value, { stream: true });
        const lines = pending.split('\n');
        pending = lines.pop();
        for (const line of lines) {
            if (line) onEvent(JSON.parse(line));
        }
    }
}

export function renderSteps(container, steps, running = false) {
    if (!steps || steps.length === 0) return;
    // Giữ nguyên trạng thái đóng/mở mà người dùng đã chọn
    const open = container.querySelector('details')?.open ?? running;
    const items = steps.map(step => `
        <li class="${escapeHtml(step.status)}">
            <i class="fas ${STEP_ICONS[step.status] ?? STEP_ICONS.done}"></i>
            <span title="${escapeHtml(step.label)}">${escapeHtml(step.label)}</span>
        </li>`).join('');
    container.innerHTML = `
        <details ${open ? 'open' : ''}>
            <summary>${running ? 'Đang tra cứu...' : `Đã tra cứu ${steps.length} bước`}</summary>
            <ul>${items}</ul>
        </details>`;
}

// Hiện chữ dần dần thay vì theo từng gói tin
export class Typewriter {
    constructor(element, onChange) {
        this.element = element;
        this.onChange = onChange;
        this.clear();
    }

    // Viết thành đoạn riêng nếu trước đó đã có chữ
    writeParagraph(text) {
        this.write((this.shown || this.waiting ? '\n\n' : '') + text);
    }

    clear() {
        this.waiting = '';
        this.shown = '';
        this.element.innerHTML = '';
    }

    write(text) {
        this.waiting += text;
        if (!this.frame) {
            this.last = performance.now();
            this.frame = requestAnimationFrame(now => this.draw(now));
        }
    }

    draw(now) {
        const seconds = (now - this.last) / 1000;
        this.last = now;
        const count = Math.ceil(Math.min(this.waiting.length, MAX_CHARS_PER_SECOND) * seconds);
        this.shown += this.waiting.slice(0, count);
        this.waiting = this.waiting.slice(count);
        this.element.innerHTML = renderMarkdown(this.shown);
        this.onChange();
        this.frame = this.waiting ? requestAnimationFrame(next => this.draw(next)) : null;
        if (!this.frame) this.onIdle?.();
    }

    // Chờ hiện hết chữ. Tab bị ẩn thì trình duyệt ngừng vẽ nên hiện luôn phần còn lại.
    async finish() {
        if (this.frame && !document.hidden) await new Promise(resolve => { this.onIdle = resolve; });
        if (this.frame) cancelAnimationFrame(this.frame);
        this.frame = null;
        this.element.innerHTML = renderMarkdown(this.shown + this.waiting);
        this.onChange();
    }
}
