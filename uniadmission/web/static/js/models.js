// Danh sách mô hình: model gọi bằng API có sẵn, và model trên máy chủ mà người dùng tự kết nối.
// Trạng thái máy chủ được hỏi lại liên tục khi trang đang mở; chỉ chọn được mô hình đang hoạt động.
import { request } from "/static/js/api.js";
import { ask } from "/static/js/dialog.js";
import { escapeHtml } from "/static/js/sanitize.js";

const PING_INTERVAL = 15_000;
const SELECTED_KEY = 'selected-model';

export function setupModels(onChange) {
    const toggle = document.getElementById('model-toggle');
    const menu = document.getElementById('model-menu');
    const list = document.getElementById('models-list');
    const toggleDot = document.getElementById('model-status');
    const toggleName = document.getElementById('model-current');
    const form = document.getElementById('server-form');
    const urlInput = document.getElementById('server-url');
    const keyInput = document.getElementById('server-key');
    const submit = document.getElementById('server-submit');
    const message = document.getElementById('server-message');

    let apiModels = [];
    let servers = [];
    let loadError = false;
    let selectedId = localStorage.getItem(SELECTED_KEY);

    // online của model API luôn là true: không ping được, lỗi thì server tự chuyển sang model dự phòng
    function selected() {
        const all = [
            ...apiModels.map(model => ({ ...model, online: true })),
            ...servers.flatMap(server => server.models.map(model => ({ ...model, online: server.online, server }))),
        ];
        return all.find(model => model.id === selectedId) ?? null;
    }

    function select(id) {
        selectedId = id;
        localStorage.setItem(SELECTED_KEY, id);
        render();
    }

    function modelButton(model, online, server) {
        const status = server ? (online ? 'Đang hoạt động' : 'Không hoạt động') : '';
        return `
            <button type="button" class="model-item ${model.id === selectedId ? 'active' : ''}"
                    data-model="${escapeHtml(model.id)}" ${online ? '' : 'disabled'}>
                ${server ? `<span class="status-dot ${online ? 'online' : 'offline'}"></span>` : ''}
                <span class="model-name">${escapeHtml(model.name)}</span>
                <span class="model-note">${status}</span>
            </button>`;
    }

    function render() {
        const parts = apiModels.map(model => modelButton(model, true, null));
        for (const server of servers) {
            parts.push(`
                <div class="server-header">
                    <span class="server-name" title="${escapeHtml(server.url)}">${escapeHtml(server.name)}</span>
                    <button type="button" class="icon-button server-remove" data-server="${escapeHtml(server.id)}"
                            title="Gỡ máy chủ" aria-label="Gỡ máy chủ ${escapeHtml(server.name)}">
                        <i class="fas fa-times"></i>
                    </button>
                </div>
                ${server.error ? `<div class="server-error">${escapeHtml(server.error)}</div>` : ''}
                ${server.models.map(model => modelButton(model, server.online, server)).join('')}`);
        }
        if (loadError) parts.push('<div class="models-notice">Không tải được danh sách mô hình</div>');
        else if (parts.length === 0) parts.push('<div class="models-notice">Chưa có mô hình nào. Hãy kết nối một máy chủ bên dưới.</div>');
        list.innerHTML = parts.join('');

        const model = selected();
        const online = Boolean(model?.online);
        toggleDot.hidden = Boolean(model) && !model.server;
        toggleDot.className = `status-dot ${online ? 'online' : 'offline'}`;
        toggleName.textContent = model?.name ?? 'Chọn mô hình';
        toggle.title = !model ? 'Chọn mô hình trả lời'
            : `Mô hình: ${model.name}${online ? '' : ' (không hoạt động)'}`;
        onChange();
    }

    let refreshes = 0; // Bỏ kết quả ping đã cũ hơn lần thêm hoặc gỡ máy chủ gần nhất
    async function refresh() {
        const current = ++refreshes;
        if (!submit.disabled && !message.classList.contains('error')) showMessage('', false);
        try {
            const found = await request('/model-servers');
            if (current !== refreshes) return true;
            servers = found;
        } catch (error) {
            if (current !== refreshes) return true;
            console.error('Không cập nhật được trạng thái máy chủ:', error);
            servers = servers.map(server => ({ ...server, online: false, error: 'Mất kết nối tới UniAdmission' }));
            render();
            return false;
        }
        render();
        return true;
    }

    async function load() {
        try {
            apiModels = await request('/models');
        } catch (error) {
            console.error('Không tải được danh sách mô hình:', error);
            loadError = true;
        }
        render();
        const known = await refresh();
        // Mô hình đã chọn không còn thì dùng mô hình mặc định. Máy chủ đang tắt thì giữ nguyên lựa chọn:
        // tự đổi sang API sẽ gửi câu hỏi tới nơi người dùng không chọn
        if (known && !selected() && apiModels.length) select(apiModels[0].id);

        setInterval(() => { if (!document.hidden) refresh(); }, PING_INTERVAL);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
    }

    function show(visible) {
        menu.hidden = !visible;
        toggle.classList.toggle('active', visible);
        if (!visible) showMessage('', false);
    }

    toggle.addEventListener('click', () => show(menu.hidden));
    // composedPath vì danh sách được vẽ lại ngay khi bấm, phần tử vừa bấm không còn nằm trong menu
    document.addEventListener('click', event => {
        const path = event.composedPath();
        const inDialog = path.some(element => element.tagName === 'DIALOG'); // Hộp hỏi lại khi gỡ máy chủ
        if (!path.includes(menu) && !path.includes(toggle) && !inDialog) show(false);
    });

    list.addEventListener('click', async event => {
        const model = event.target.closest('[data-model]');
        if (model) {
            select(model.dataset.model);
            show(false);
            return;
        }
        const remove = event.target.closest('[data-server]');
        if (!remove) return;
        const server = servers.find(s => s.id === remove.dataset.server);
        if (!await ask(`Gỡ máy chủ ${server.name}?`, 'Gỡ')) return;
        try {
            await request(`/model-servers/${server.id}`, { method: 'DELETE' });
            refreshes++;
            servers = servers.filter(s => s !== server);
            if (!selected() && apiModels.length) select(apiModels[0].id);
            else render();
        } catch (error) {
            showMessage(error.message, true);
        }
    });

    function showMessage(text, isError) {
        message.textContent = text;
        message.classList.toggle('error', isError);
    }

    form.addEventListener('submit', async event => {
        event.preventDefault();
        submit.disabled = true;
        showMessage('Đang kết nối...', false);
        try {
            const server = await request('/model-servers', {
                method: 'POST', body: { url: urlInput.value, api_key: keyInput.value },
            });
            refreshes++;
            const known = servers.findIndex(s => s.id === server.id);
            if (known >= 0) servers[known] = server;
            else servers.push(server);
            form.reset();
            showMessage(`Đã kết nối ${server.name}, tìm thấy ${server.models.length} mô hình`, false);
            select(server.models[0].id);
        } catch (error) {
            showMessage(error.message, true);
        } finally {
            submit.disabled = false;
        }
    });

    return { selected, load };
}
