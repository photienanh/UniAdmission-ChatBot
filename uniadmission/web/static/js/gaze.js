// Đầu và mắt con cú hướng theo chuột. Ảnh owl-gaze.webp có sẵn 9 x 5 góc nhìn, ở đây chỉ chọn ô cần hiện
const SHEET = '/static/img/owl-gaze.webp';
const COLUMNS = 9, ROWS = 5;
const REACH = 420; // Chuột cách bao xa (px) thì quay hết cỡ
const BORED_AFTER = 6000; // Chuột đứng yên lâu thì nhìn thẳng lại

const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const heads = [];
let target = null; // Điểm đang được nhìn, theo toạ độ màn hình
let loaded = false;
let frame = 0;
let bored;

export function lookAt(x, y) {
    if (!loaded) return;
    target = { x, y };
    clearTimeout(bored);
    bored = setTimeout(() => { target = null; redraw(); }, BORED_AFTER);
    redraw();
}

// Con cú trong `button` nhìn theo chuột khi button có lớp `resting`
export function follow(button) {
    if (still) return;
    const view = document.createElement('span');
    view.className = 'gaze';
    button.append(view);
    heads.push({ button, view, x: 0, y: 0 });
    if (heads.length > 1) return;

    // Ảnh nặng nên chỉ tải khi thấy chuột: điện thoại không cần. Chưa tải xong thì vẫn hiện dáng thường
    let sheet = null;
    addEventListener('pointermove', event => {
        if (event.pointerType !== 'mouse') return;
        if (sheet) {
            lookAt(event.clientX, event.clientY);
            return;
        }
        sheet = new Image();
        sheet.onload = () => {
            loaded = true;
            document.documentElement.classList.add('gaze-ready');
            lookAt(event.clientX, event.clientY);
        };
        sheet.src = SHEET;
    }, { passive: true });
}

const limit = value => Math.max(-1, Math.min(1, value));

function redraw() {
    frame ||= requestAnimationFrame(draw);
}

function draw() {
    frame = 0;
    let moving = false;
    for (const head of heads) {
        if (!head.button.classList.contains('resting')) continue;
        const box = head.button.getBoundingClientRect();
        if (!box.width) continue;
        const goalX = target ? limit((target.x - box.left - box.width / 2) / REACH) : 0;
        const goalY = target ? limit((target.y - box.top - box.height * .4) / REACH) : 0; // Mắt ở khoảng 40% chiều cao
        head.x += (goalX - head.x) * .16;
        head.y += (goalY - head.y) * .16;
        if (Math.abs(goalX - head.x) + Math.abs(goalY - head.y) > .01) moving = true;
        const column = Math.round((head.x + 1) / 2 * (COLUMNS - 1)), row = Math.round((head.y + 1) / 2 * (ROWS - 1));
        head.view.style.backgroundPosition = `${column / (COLUMNS - 1) * 100}% ${row / (ROWS - 1) * 100}%`;
    }
    if (moving) redraw();
}
