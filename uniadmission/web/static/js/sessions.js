// Danh sách cuộc trò chuyện ở thanh bên
import { request } from "/static/js/api.js";
import { escapeHtml } from "/static/js/sanitize.js";

const DEFAULT_TITLE = 'UniAdmission Chatbot';

// onOpen(messages): hiện các tin nhắn, mảng rỗng là đoạn chat mới
export function setupSessions(onOpen) {
    const list = document.getElementById('sessions');
    const title = document.getElementById('chat-title');
    let sessions = [];
    let currentId = null;

    function render() {
        list.innerHTML = sessions.map(session => `
            <div class="session ${session.id === currentId ? 'active' : ''}" data-id="${escapeHtml(session.id)}">
                <button class="session-open" title="${escapeHtml(session.title)}">${escapeHtml(session.title)}</button>
                <button class="session-delete" aria-label="Xóa cuộc trò chuyện"><i class="fas fa-trash"></i></button>
            </div>`).join('');
        title.textContent = sessions.find(session => session.id === currentId)?.title ?? DEFAULT_TITLE;
    }

    function setCurrent(id) {
        currentId = id;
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

    function startNew() {
        setCurrent(null);
        onOpen([]);
    }

    async function open(id) {
        const previous = currentId;
        setCurrent(id);
        try {
            const { messages } = await request(`/session/${id}/messages`);
            if (currentId === id) onOpen(messages); // Có thể đã bấm sang cuộc trò chuyện khác
        } catch (error) {
            if (currentId === id) setCurrent(previous);
            alert(error.message);
        }
    }

    async function remove(id) {
        if (!confirm('Bạn có chắc muốn xóa cuộc trò chuyện này?')) return;
        try {
            await request(`/session/${id}`, { method: 'DELETE' });
            if (currentId === id) startNew();
            await refresh();
        } catch (error) {
            alert(error.message);
        }
    }

    list.addEventListener('click', event => {
        const id = event.target.closest('.session')?.dataset.id;
        if (!id) return;
        if (event.target.closest('.session-delete')) remove(id);
        else open(id);
    });

    return { current: () => currentId, setCurrent, startNew, refresh };
}
