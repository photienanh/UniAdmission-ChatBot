// Danh sách cuộc trò chuyện ở thanh bên
import { request } from "/static/js/api.js";
import { ask, tell } from "/static/js/dialog.js";
import { escapeHtml } from "/static/js/sanitize.js";

const DEFAULT_TITLE = 'Đoạn chat mới';
const SITE = 'UniAdmission';

// Địa chỉ trang: /chat là đoạn chat mới, /chat/<id> là một cuộc trò chuyện
const pathOf = id => (id ? `/chat/${id}` : '/chat');
const idInPath = () => window.location.pathname.match(/^\/chat\/([^/]+)$/)?.[1] ?? null;

// onOpen(messages): hiện các tin nhắn, mảng rỗng là đoạn chat mới
export function setupSessions(onOpen) {
    const list = document.getElementById('sessions');
    const title = document.getElementById('chat-title');
    let sessions = null; // null: chưa tải xong
    list.innerHTML = '<div class="glider"></div><div></div>';
    const [glider, rows] = list.children;
    let currentId = null;

    function render() {
        rows.innerHTML = (sessions ?? []).map(session => `
            <div class="session ${session.id === currentId ? 'active' : ''}" data-id="${escapeHtml(session.id)}">
                <a class="session-open" href="${escapeHtml(pathOf(session.id))}" title="${escapeHtml(session.title)}">${escapeHtml(session.title)}</a>
                <button class="session-delete" aria-label="Xóa cuộc trò chuyện"><i class="fas fa-trash"></i></button>
            </div>`).join('');
        if (sessions?.length === 0) {
            rows.innerHTML = '<div class="no-sessions"><img src="/static/img/owl-sleepy.webp" alt="">Chưa có đoạn chat nào. Hỏi một câu để bắt đầu nhé.</div>';
        }
        slide();
        const name = sessions?.find(session => session.id === currentId)?.title;
        title.textContent = name ?? DEFAULT_TITLE;
        document.title = `${name ?? DEFAULT_TITLE} - ${SITE}`;
    }

    // Viên nền nằm ngoài phần được vẽ lại nên trượt được từ đoạn chat cũ sang đoạn chat mới
    function slide() {
        const active = rows.querySelector('.active');
        glider.style.opacity = active ? 1 : 0;
        if (!active) return;
        glider.style.height = `${active.offsetHeight}px`;
        glider.style.transform = `translateY(${active.offsetTop}px)`;
    }

    // push: thêm một bước để nút Quay lại dùng được; mặc định là sửa luôn địa chỉ hiện tại
    function setCurrent(id, push = false) {
        currentId = id;
        if (window.location.pathname !== pathOf(id)) {
            window.history[push ? 'pushState' : 'replaceState'](null, '', pathOf(id));
        }
        render();
    }

    async function refresh() {
        try {
            sessions = await request('/sessions');
            render();
        } catch (error) {
            console.error('Không tải được lịch sử:', error);
        }
    }

    function startNew(push = true) {
        setCurrent(null, push);
        onOpen([]);
    }

    async function open(id, push = false) {
        const previous = currentId;
        setCurrent(id, push);
        try {
            const { messages } = await request(`/session/${id}/messages`);
            if (currentId === id) onOpen(messages); // Có thể đã bấm sang cuộc trò chuyện khác
        } catch (error) {
            if (currentId === id) setCurrent(previous);
            tell(error.message);
        } finally {
            document.getElementById('layout').classList.remove('opening');
        }
    }

    // Mở cuộc trò chuyện ghi trong địa chỉ: lúc vào trang và khi bấm Quay lại, Tiến tới
    function openFromPath() {
        const id = idInPath();
        if (id === currentId) return;
        if (id) open(id);
        else startNew(false);
    }

    window.addEventListener('popstate', openFromPath);

    async function remove(id) {
        if (!await ask('Bạn có chắc muốn xóa cuộc trò chuyện này?', 'Xóa')) return;
        try {
            await request(`/session/${id}`, { method: 'DELETE' });
            if (currentId === id) startNew(false);
            await refresh();
        } catch (error) {
            tell(error.message);
        }
    }

    list.addEventListener('click', event => {
        const id = event.target.closest('.session')?.dataset.id;
        if (!id) return;
        if (event.target.closest('.session-delete')) {
            remove(id);
            return;
        }
        if (event.ctrlKey || event.metaKey || event.shiftKey) return; // Để trình duyệt mở tab hoặc cửa sổ mới
        event.preventDefault();
        open(id, true);
    });

    return { current: () => currentId, setCurrent, startNew, refresh, openFromPath };
}
