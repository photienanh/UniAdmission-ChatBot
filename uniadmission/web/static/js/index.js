// Trang chat: nối thanh bên, danh sách mô hình và khung tin nhắn với nhau
import { readEvents, renderSteps, Typewriter } from "/static/js/agent.js";
import { request, send } from "/static/js/api.js";
import { tell } from "/static/js/dialog.js";
import { addMessage, addSources, clearMessages, followEnd, markEnded } from "/static/js/messages.js";
import { setupModels } from "/static/js/models.js";
import { setupPet } from "/static/js/pet.js";
import { rotateWords } from "/static/js/pill.js";
import { setupSessions } from "/static/js/sessions.js";
import { closeSources } from "/static/js/sources.js";

const MAX_INPUT_HEIGHT = 200;
const CONTINUE = 'Viết tiếp câu trả lời trên từ chỗ đang dở';
const SAVE_DELAY = 500; // Chờ server lưu phần đã viết sau khi bị dừng

const layout = document.getElementById('layout');
const form = document.getElementById('chat-form');
const input = document.getElementById('user-input');
const sendButton = document.getElementById('send-button');
const userMenu = document.getElementById('user-menu');

const pet = setupPet();
const models = setupModels(updateInput);
const sessions = setupSessions(messages => {
    clearMessages();
    closeSources();
    messages.forEach(addMessage);
    updateInput();
    closeSidebarOnPhone();
});

// --- Ô nhập ---

function canSend() {
    // Câu trả lời đang viết của cuộc trò chuyện khác không nằm trong trang nên không cản
    return input.value.trim() !== '' && models.selected()?.online && !document.querySelector('.message.pending');
}

function updateInput() {
    // Trong lúc trả lời, nút gửi thành nút dừng
    const answering = document.querySelector('.message.pending') !== null;
    sendButton.disabled = !answering && !canSend();
    sendButton.classList.toggle('stop', answering);
    sendButton.setAttribute('aria-label', answering ? 'Dừng trả lời' : 'Gửi');
    sendButton.firstElementChild.className = answering ? 'fas fa-stop' : 'fas fa-arrow-up';
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight, MAX_INPUT_HEIGHT)}px`;
}

input.addEventListener('input', updateInput);
input.addEventListener('keydown', event => {
    // isComposing: Enter để chốt chữ trong bộ gõ, chưa phải để gửi
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    form.requestSubmit();
});

document.getElementById('examples').addEventListener('click', event => {
    const example = event.target.closest('button');
    if (!example) return;
    input.value = example.innerText.trim();
    updateInput();
    input.focus();
});

form.addEventListener('submit', event => {
    event.preventDefault();
    if (!canSend()) return;
    const text = input.value.trim();
    input.value = '';
    submit(text);
});

sendButton.addEventListener('click', event => {
    const pending = document.querySelector('.message.pending');
    if (!pending) return;
    event.preventDefault();
    pending.dispatchEvent(new Event('stop'));
});

document.getElementById('messages').addEventListener('continue', () => {
    if (!document.querySelector('.message.pending') && models.selected()?.online) submit(CONTINUE);
});

function submit(text) {
    addMessage({ role: 'user', text });
    ask(text, addMessage({ role: 'bot', pending: true }));
    updateInput();
}

// --- Hỏi agent ---

async function ask(text, message) {
    const stepsElement = message.querySelector('.steps');
    const typewriter = new Typewriter(message.querySelector('.message-text'), () => {
        if (message.isConnected) followEnd();
    });
    const steps = [];
    const controller = new AbortController();
    message.addEventListener('stop', () => controller.abort());
    let result = null;
    pet.react('waiting');
    try {
        const response = await send('/chat', {
            method: 'POST', body: { text, session_id: sessions.current(), model_id: models.selected().id },
            signal: controller.signal,
        });
        await readEvents(response, event => {
            if (event.type === 'start') {
                // Người dùng có thể đã mở cuộc trò chuyện khác trong lúc chờ
                if (message.isConnected) sessions.setCurrent(event.session_id);
            } else if (event.type === 'step') {
                steps[event.id] = event;
                renderSteps(stepsElement, steps, true);
                if (message.isConnected) followEnd();
            } else if (event.type === 'text') {
                if (message.isConnected) pet.react('writing');
                typewriter.write(event.text);
            } else if (event.type === 'discard') {
                typewriter.clear();
                if (message.isConnected) pet.react('searching');
            } else {
                result = event;
            }
        });
        if (!result) throw new Error('kết nối bị ngắt giữa chừng.');
        if (result.type === 'error') {
            message.classList.add('failed');
            typewriter.writeParagraph(result.message);
        }
    } catch (error) {
        if (controller.signal.aborted) {
            result = { ended: 'stopped' };
            steps.forEach(step => { if (step.status === 'running') step.status = 'error'; });
            await new Promise(resolve => setTimeout(resolve, SAVE_DELAY));
        } else {
            console.error(error);
            message.classList.add('failed');
            typewriter.writeParagraph(`Xin lỗi, có lỗi xảy ra: ${error.message}`);
        }
    }
    await typewriter.finish();
    renderSteps(stepsElement, steps);
    addSources(message, result?.sources);
    markEnded(message, result?.ended);
    message.classList.remove('pending');
    pet.react(message.classList.contains('failed') ? 'failed' : 'done');
    updateInput();
    sessions.refresh();
}

// --- Thanh bên ---

// 'sidebar-toggled' đảo trạng thái mặc định: máy tính mở sẵn, điện thoại đóng sẵn
const phone = window.matchMedia('(max-width: 768px)');

function closeSidebarOnPhone() {
    if (phone.matches) layout.classList.remove('sidebar-toggled');
}

document.getElementById('sidebar-toggle').addEventListener('click', event => {
    event.stopPropagation();
    layout.classList.toggle('sidebar-toggled');
});
document.getElementById('chat').addEventListener('click', closeSidebarOnPhone);
document.getElementById('new-chat').addEventListener('click', () => {
    sessions.startNew();
    input.focus();
});

document.addEventListener('click', event => {
    if (!userMenu.contains(event.target)) userMenu.open = false;
});
document.getElementById('logout').addEventListener('click', async () => {
    try {
        await request('/api/auth/logout', { method: 'POST' });
        window.location.replace('/login');
    } catch {
        // Cookie là HttpOnly nên chỉ server xoá được: không giả vờ là đã đăng xuất
        tell('Đăng xuất thất bại, vui lòng thử lại.');
    }
});

// Chỉ đổi chữ khi màn chào đang hiện
rotateWords(document.getElementById('pill'), () => document.hidden || document.getElementById('messages').childElementCount > 0);

models.load();
sessions.openFromPath();
sessions.refresh();
