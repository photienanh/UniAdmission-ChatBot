// Con cú chơi trong trang chat: tự bày trò ở chỗ trống hai bên cột tin nhắn, phản ứng theo cuộc trò chuyện,
// chọc được và nhấc lên thả xuống được. Ở màn chào thì con cú lớn đảm nhận, không có con nhỏ.
import { follow, lookAt } from "/static/js/gaze.js";

const OFF_KEY = 'owl-hidden';
const COLUMN = 870; // --column trong chat.css
const PERCHES = '.message.user .message-text, .sources-button'; // Ngoài ô nhập, thả con cú trúng mấy thứ này thì nó đứng lên trên
const FEET = .08; // Chân cách mép dưới của ảnh bao nhiêu phần chiều cao
const SLEEP_AFTER = 60_000;
const POSES = ['wave', 'read', 'cheer', 'hide', 'peek', 'sleepy', 'sleep', 'juggle-1', 'juggle-2', 'juggle-3'];
const BALLS = [1, 2, 3].map(frame => `<img src="/static/img/owl-juggle-${frame}.webp" alt="">`).join('') + '<span></span>'.repeat(3);
const MOVES = ['breathe', 'hop', 'spin', 'wiggle', 'look', 'read', 'dizzy'];
const LINES = [
    'Nhớ cho mình biết tổ hợp môn nhé!', 'Điểm chuẩn mỗi năm một khác đó.', 'Hỏi theo tỉnh cũng được nha.',
    'Nguồn ở nút vàng dưới câu trả lời ấy.', 'Đừng chọc, mình đang học bài!', 'Học phí cũng nên hỏi trước nhé.',
    'Mũ này mình đợi mãi mới được đội.', 'Nhấc mình lên thử xem!',
];

const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const wait = ms => new Promise(done => setTimeout(done, ms));
const random = (from, to) => from + Math.random() * (to - from);
const pick = list => list[Math.floor(Math.random() * list.length)];

// Một con cú bấm được. Trò mới luôn cắt ngang trò đang diễn
class Owl {
    constructor(button) {
        this.button = button;
        this.image = button.querySelector('img');
        this.turn = 0;
        this.pokes = [];
        this.busy = false;
        follow(button);
        this.rest();
    }

    pose(name) {
        this.button.classList.remove('resting');
        this.image.src = `/static/img/owl-${name}.webp`;
    }

    move(name) {
        this.button.classList.remove(...MOVES);
        this.button.offsetWidth; // Để chuyển động chạy lại từ đầu
        this.button.classList.add(name);
    }

    prop(name, html) {
        const element = document.createElement('div');
        element.className = name;
        element.innerHTML = html;
        this.button.append(element);
        return element;
    }

    clear() {
        this.button.querySelectorAll('div').forEach(element => element.remove());
    }

    rest() {
        this.clear();
        this.pose('wave');
        this.move('breathe');
        this.button.classList.add('resting');
    }

    say(text) {
        this.button.querySelector('.bubble')?.remove();
        const bubble = this.prop('bubble', '');
        bubble.textContent = text;
        // Không để lời thoại tràn khỏi khung chat
        const frame = this.button.closest('.chat').getBoundingClientRect();
        const box = this.button.getBoundingClientRect();
        const center = box.left + box.width / 2, half = bubble.offsetWidth / 2 + 10;
        const shift = Math.max(frame.left + half - center, 0) + Math.min(frame.right - half - center, 0);
        bubble.style.setProperty('--shift', `${shift}px`);
    }

    // steps: [dáng, chuyển động, thời gian, đồ chơi hoặc lời thoại]
    async act(steps) {
        const turn = ++this.turn;
        this.busy = true;
        for (const [pose, move, time, extra] of steps) {
            this.clear();
            this.pose(pose);
            this.move(move);
            if (extra === 'balls') this.prop('balls', BALLS);
            else if (extra === 'zzz') this.prop('zzz', '<span>z</span><span>z</span><span>z</span>');
            else if (extra) this.say(extra);
            await wait(time);
            if (turn !== this.turn) return false;
        }
        this.busy = false;
        this.rest();
        return true;
    }

    poke() {
        const now = Date.now();
        this.pokes = [...this.pokes.filter(time => now - time < 2500), now];
        if (this.pokes.length >= 5) {
            this.pokes = [];
            return this.act([['sleepy', 'spin', 1000], ['sleepy', 'dizzy', 2200, 'Chóng mặt quá...']]);
        }
        return this.act([[pick(['cheer', 'wave', 'hide']), pick(['hop', 'wiggle', 'spin']), 2800, pick(LINES)]]);
    }
}

const TRICKS = [
    [['cheer', 'breathe', 5200, 'balls'], ['cheer', 'hop', 1100]],
    [['read', 'read', 6500]],
    [['hide', 'breathe', 1500], ['peek', 'breathe', 1100], ['hide', 'breathe', 1200], ['cheer', 'hop', 1300, 'Ú oà!']],
    [['wave', 'look', 2600]],
    [['cheer', 'spin', 1000], ['cheer', 'hop', 1100]],
    [['wave', 'wiggle', 1800]],
];

// Phản ứng khi chạm đất, tuỳ rơi từ cao bao nhiêu (px)
function landing(fall) {
    if (fall < 40) return [['cheer', 'wiggle', 1700, pick(['Êm quá!', 'Cảm ơn nha!', 'Nhẹ tay ghê!'])]];
    if (fall < 170) return [['cheer', 'hop', 1500, pick(['Hạ cánh an toàn!', 'Hú hú!', 'Vui ghê!'])]];
    const ouch = ['sleepy', 'dizzy', 1500, pick(['Ui da!', 'Từ từ thôi!', 'Đau mông quá!'])];
    if (fall < 430) return [ouch, ['cheer', 'hop', 1100]];
    return [['sleepy', 'spin', 1000], ['sleepy', 'dizzy', 1900, pick(['Cao quá trời ơi!', 'Thấy toàn sao...', 'Tưởng biết bay chứ!'])], ['cheer', 'hop', 1100]];
}

export function setupPet() {
    const chat = document.getElementById('chat');
    const messages = document.getElementById('messages');
    const scroller = document.getElementById('chat-scroll');
    const composer = document.querySelector('.composer');
    const form = document.getElementById('chat-form');
    const toggle = document.getElementById('owl-toggle');
    const big = new Owl(document.getElementById('welcome-owl'));

    const layer = document.createElement('div');
    layer.className = 'pet';
    layer.innerHTML = '<div class="pet-spot"><button type="button" class="owl-toy" tabindex="-1" aria-label="Chọc con cú"><img alt=""></button></div>';
    composer.before(layer);
    const spot = layer.firstElementChild;
    const small = new Owl(spot.firstElementChild);

    let hidden = localStorage.getItem(OFF_KEY) === '1';
    let place = '';
    let perch = null; // Đang đứng trên tin nhắn hay nút nguồn nào: { element, left }
    let waiting = null; // Mỗi câu hỏi một khoá riêng, để hai câu liền nhau không diễn chồng lên nhau
    let lastActive = Date.now();

    POSES.forEach(name => { new Image().src = `/static/img/owl-${name}.webp`; });

    const chatting = () => messages.childElementCount > 0;
    const isUp = () => spot.classList.contains('up');

    // Chỗ trống hai bên cột tin nhắn; hẹp quá thì chỉ còn nấp sau ô nhập
    function room() {
        const width = chat.clientWidth;
        const column = Math.min(COLUMN, width - 48);
        const side = (width - column) / 2;
        return { width, column, side, wide: side >= 92 };
    }

    function stand(name) {
        const { width, column, side, wide } = room();
        spot.style.translate = '';
        place = wide ? name : 'composer';
        const size = wide ? Math.min(side - 12, 136) : 88;
        spot.style.setProperty('--size', `${size}px`);
        if (place === 'composer') {
            spot.style.left = `${(width + column) / 2 - size - 26}px`;
            spot.style.bottom = `${chat.getBoundingClientRect().bottom - form.getBoundingClientRect().top - size * .42}px`;
        } else {
            spot.style.left = `${place === 'left' ? (side - size) / 2 : width - (side + size) / 2}px`;
            spot.style.bottom = '6px';
        }
        spot.style.setProperty('--talk', `${place === 'composer' ? 190 : Math.max(side - 20, 120)}px`);
    }

    async function down() {
        perch = null;
        if (!isUp()) return;
        spot.classList.remove('up');
        await wait(480);
    }

    async function up(name) {
        await down();
        if (hidden || !chatting()) return;
        stand(name);
        small.rest();
        spot.offsetWidth;
        spot.classList.add('up');
        await wait(still ? 0 : 750);
    }

    // Mép trên của một vật, tính từ chỗ đứng: số âm là ở trên cao
    function topOf(element) {
        return element.getBoundingClientRect().top + spot.offsetHeight * FEET - (chat.getBoundingClientRect().bottom - 6);
    }

    // Đang nhảy hoặc đang rơi thì không bắt được, kẻo vị trí bị nhảy cóc
    async function travel(path, rises, duration) {
        small.busy = true;
        small.button.classList.remove(...MOVES);
        small.button.style.pointerEvents = 'none';
        spot.animate(path, { duration });
        await spot.animate(rises, { duration }).finished;
        small.button.style.pointerEvents = '';
    }

    // Nhảy lóc cóc trên nóc ô nhập tới chỗ đứng. `away`: đang cách chỗ đứng bao xa theo bề ngang
    async function hopHome(away, hops, startY) {
        const top = topOf(form);
        const rises = [];
        for (let i = 0; i < hops; i++) {
            const start = i === 0 ? startY : top, end = i === hops - 1 ? 0 : top;
            rises.push({ transform: `translateY(${start}px) scale(1.1, .86)`, offset: i / hops, easing: 'ease-out' });
            rises.push({ transform: `translateY(${Math.min(start, end) - 34}px) scale(.96, 1.05)`, offset: (i + .5) / hops, easing: 'ease-in' });
        }
        rises.push({ transform: 'translateY(0) scale(1.1, .86)', offset: 1 });
        spot.style.translate = '';
        await travel([{ translate: `${away}px` }, { translate: '0px' }], rises, hops * 340);
    }

    // Đi theo tin nhắn khi cuộn hoặc khi câu trả lời dài ra; tin nhắn trôi khỏi màn hình thì nhảy xuống
    function ride() {
        if (!perch) return;
        const box = perch.element.getBoundingClientRect();
        if (!perch.element.isConnected || box.top < scroller.getBoundingClientRect().top + 12 || box.top > form.getBoundingClientRect().top) {
            leavePerch();
            return;
        }
        const left = box.left + perch.left - chat.getBoundingClientRect().left - spot.offsetLeft;
        spot.style.translate = `${left}px ${topOf(perch.element)}px`;
        requestAnimationFrame(ride);
    }

    // Nhảy từ trên tin nhắn xuống chỗ trống gần nhất
    async function leavePerch() {
        perch = null;
        small.turn++;
        small.clear();
        small.pose('wave');
        const [away, height] = spot.style.translate.split(' ').map(parseFloat);
        spot.style.translate = '';
        await travel([{ translate: `${away}px` }, { translate: '0px' }], [
            { transform: `translateY(${height}px) scale(1.1, .86)`, easing: 'ease-out' },
            { transform: `translateY(${height - 40}px) scale(.96, 1.05)`, offset: .3, easing: 'ease-in' },
            { transform: 'translateY(0) scale(1.14, .82)', offset: .86, easing: 'ease-out' },
            { transform: 'none' },
        ], 520 + Math.min(Math.abs(height), 700) * .7);
        small.busy = false;
        if (!waiting) small.act([['cheer', 'hop', 1100]]);
    }

    async function cross() {
        if (perch) {
            await leavePerch();
            return;
        }
        if (!await small.act([['wave', 'look', 1300, 'Qua bên kia chơi!']]) || !isUp()) return;
        const from = spot.offsetLeft;
        stand(place === 'left' ? 'right' : 'left');
        await hopHome(from - spot.offsetLeft, 5, 0);
        small.busy = false;
        if (!waiting) small.rest();
    }

    // Vật đầu tiên nằm dưới chân con cú khi thả tại `box`; không có thì là sàn
    function surfaceUnder(box) {
        const center = box.left + box.width / 2, feet = box.bottom - box.height * FEET;
        const view = scroller.getBoundingClientRect();
        return [form, ...messages.querySelectorAll(PERCHES)]
            .map(element => ({ element, rect: element.getBoundingClientRect() }))
            .filter(({ element, rect }) => center > rect.left && center < rect.right && rect.top > feet - box.height * .3
                && (element === form || (rect.top > view.top + 12 && rect.top < view.bottom)))
            .sort((a, b) => a.rect.top - b.rect.top)[0]?.element ?? null;
    }

    // Thả ở khoảng trống bên nào thì đứng luôn bên đó. Trúng tin nhắn, nút nguồn thì đứng trên đó chơi;
    // trúng ô nhập thì rơi lên nóc rồi nhảy sang bên gần nhất
    async function land(box) {
        const frame = chat.getBoundingClientRect();
        const surface = surfaceUnder(box);
        stand(box.left + box.width / 2 - frame.left < room().width / 2 ? 'left' : 'right');
        const away = box.left - frame.left - spot.offsetLeft;
        const height = box.bottom - (frame.bottom - 6);
        const ground = surface ? topOf(surface) : 0;
        const fall = Math.max(ground - height, 0);
        const force = Math.min(fall / 170, 1); // Đặt nhẹ thì không nảy, không bẹp
        const duration = still ? 1 : 180 + force * 240 + Math.min(Math.abs(height - ground), 700) * .9;
        await travel([{ translate: `${away}px` }, { translate: `${away}px`, offset: .55 }, { translate: `${surface ? away : 0}px` }], [
            { transform: `translateY(${height}px)`, easing: 'cubic-bezier(.5, 0, .9, .5)' },
            { transform: `translateY(${ground}px) scale(${1 + force * .14}, ${1 - force * .18})`, offset: .55, easing: 'ease-out' },
            { transform: `translateY(${ground - force * 24}px)`, offset: .74, easing: 'ease-in' },
            { transform: `translateY(${ground}px) scale(${1 + force * .05}, ${1 - force * .06})`, offset: .9 },
            { transform: `translateY(${ground}px)` },
        ], duration);
        if (!surface) {
            small.act(landing(fall));
            return;
        }
        spot.style.translate = `${away}px ${ground}px`;
        if (surface !== form) {
            perch = { element: surface, left: box.left - surface.getBoundingClientRect().left };
            ride();
            if (perch) small.act(landing(fall));
            return;
        }
        const steps = landing(fall);
        await small.act(steps.length > 1 ? steps.slice(0, -1) : steps); // Cú nhảy mừng để dành tới khi về chỗ đứng
        if (small.button.classList.contains('held') || !isUp()) return; // Lại bị nhấc lên, hoặc đã đổi đoạn chat
        await hopHome(away, still ? 1 : Math.max(1, Math.round(Math.abs(away) / 150)), ground);
        small.busy = false;
        if (!waiting) small.act([['cheer', 'hop', 1100]]);
    }

    // Trò lặp tới khi có câu trả lời
    async function waitForAnswer() {
        const mine = waiting = Symbol();
        if (!isUp()) await up(pick(['left', 'right']));
        while (waiting === mine && !hidden) {
            if (!await small.act([['cheer', 'breathe', 4500, 'balls']])) await wait(1500);
        }
        if (!waiting && !small.busy && !room().wide) down(); // Trả lời xong trước khi kịp trồi lên
    }

    // Gọi từ index.js: 'waiting' lúc gửi câu hỏi, 'done' hoặc 'failed' lúc xong
    async function react(event) {
        lastActive = Date.now();
        if (still) return;
        if (event === 'waiting') {
            waitForAnswer();
            return;
        }
        waiting = null;
        if (hidden || !isUp() || small.button.classList.contains('held')) return;
        if (event === 'failed') await small.act([['sleepy', 'wiggle', 3200, 'Ôi, lỗi mất rồi. Thử lại nhé?']]);
        else await small.act([['cheer', 'hop', 2600, 'Xong rồi!']]);
        if (!room().wide && !waiting) down(); // Màn hình hẹp: diễn xong thì trốn, không che tin nhắn
    }

    async function play() {
        while (true) {
            await wait(random(5000, 10_000));
            if (document.hidden || hidden || still) continue;
            const owl = chatting() ? small : big;
            if (owl.busy || waiting || owl.button.classList.contains('held')) continue;
            if (Date.now() - lastActive > SLEEP_AFTER) {
                if (owl === big || isUp()) await owl.act([['sleep', 'breathe', 30_000, 'zzz']]);
                continue;
            }
            if (owl === small) {
                if (!room().wide) continue; // Màn hình hẹp chỉ hiện khi có việc
                if (!isUp()) await up(pick(['left', 'right']));
                else if (Math.random() < .4) {
                    await cross();
                    continue;
                }
                if (small.busy) continue;
            }
            await owl.act(pick(TRICKS));
        }
    }

    // --- Nhấc lên và thả rơi ---
    function makeDraggable(owl, fall) {
        const button = owl.button;
        let start = null;
        button.addEventListener('pointerdown', event => {
            start = { x: event.clientX, y: event.clientY, moved: false };
            button.setPointerCapture(event.pointerId);
        });
        button.addEventListener('pointermove', event => {
            if (!start) return;
            const x = event.clientX - start.x, y = event.clientY - start.y;
            if (!start.moved && Math.hypot(x, y) < 6) return;
            if (!start.moved) {
                start.moved = true;
                if (owl === small) perch = null;
                owl.turn++; // Cắt ngang trò đang diễn
                owl.busy = true;
                owl.clear();
                owl.pose('hide');
                button.classList.remove(...MOVES);
                button.classList.add('held');
            }
            start.dx = x;
            start.dy = y;
            button.style.transform = `translate(${x}px, ${y}px)`;
        });
        const drop = () => {
            if (!start) return;
            const { moved, dx, dy } = start;
            start = null;
            if (!moved) return;
            const box = button.getBoundingClientRect();
            button.classList.remove('held');
            button.style.transform = '';
            fall({ box, dx, dy });
        };
        button.addEventListener('pointerup', event => {
            const poked = start && !start.moved;
            drop();
            if (poked && event.button === 0) owl.poke();
        });
        button.addEventListener('pointercancel', drop);
        // Bấm bằng bàn phím không có pointerup
        button.addEventListener('click', event => { if (event.detail === 0) owl.poke(); });
    }

    // Con lớn, và con nhỏ lúc nấp sau ô nhập: rơi nhanh dần, nảy lên rồi về chỗ cũ
    async function dropBack(owl, { dx, dy }) {
        const fall = Math.max(-dy, 0);
        const force = Math.min(fall / 170, 1);
        const duration = still ? 1 : 1.6 * Math.min(180 + Math.hypot(dx, dy) * .9, 900);
        await owl.button.animate([
            { transform: `translate(${dx}px, ${dy}px)`, easing: 'cubic-bezier(.5, 0, .9, .5)' },
            { transform: `translate(${dx * .3}px, 0) scale(${1 + force * .12}, ${1 - force * .16})`, offset: .55, easing: 'ease-out' },
            { transform: `translate(${dx * .14}px, ${force * -22}px)`, offset: .74, easing: 'ease-in' },
            { transform: `translate(0, 0) scale(${1 + force * .05}, ${1 - force * .06})`, offset: .9 },
            { transform: 'none' },
        ], { duration }).finished;
        owl.act(landing(fall));
    }

    makeDraggable(big, drop => dropBack(big, drop));
    makeDraggable(small, drop => (room().wide ? land(drop.box) : dropBack(small, drop)));

    // --- Ẩn hiện ---
    function drawToggle() {
        toggle.lastElementChild.textContent = hidden ? 'Hiện con cú' : 'Ẩn con cú';
    }

    toggle.addEventListener('click', () => {
        hidden = !hidden;
        localStorage.setItem(OFF_KEY, hidden ? '1' : '0');
        drawToggle();
        if (hidden) down();
        else if (room().wide) up('right');
    });

    function sync() {
        if (!chatting()) down();
        else if (!isUp() && !hidden && room().wide) up('right');
    }

    // Đổi đoạn chat xoá hết tin nhắn rồi thêm lại ngay, nên chờ một nhịp
    let timer;
    new MutationObserver(() => { clearTimeout(timer); timer = setTimeout(sync, 60); }).observe(messages, { childList: true });
    new ResizeObserver(() => {
        if (perch || small.button.classList.contains('held')) return;
        if (!isUp()) sync();
        else if (room().wide || waiting) stand(place === 'composer' ? 'right' : place);
        else down(); // Khung chat vừa hẹp lại, ví dụ khi mở ngăn nguồn
    }).observe(chat);

    // Đang gõ thì nhìn vào chữ
    form.addEventListener('input', event => {
        const box = event.target.getBoundingClientRect();
        lookAt(box.left + Math.min(event.target.value.length * 8, box.width), box.bottom - 16);
    });

    // Người dùng quay lại thì dậy
    for (const name of ['keydown', 'pointerdown']) {
        document.addEventListener(name, () => {
            const slept = Date.now() - lastActive > SLEEP_AFTER;
            lastActive = Date.now();
            const owl = chatting() ? small : big;
            if (slept && owl.button.querySelector('.zzz')) owl.act([['wave', 'hop', 1300, 'Ơ, bạn quay lại rồi!']]);
        });
    }

    drawToggle();
    play();
    return { react };
}
