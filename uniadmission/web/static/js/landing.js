// Trang giới thiệu: hội thoại mẫu và các chuyển động theo cuộn
const $ = id => document.getElementById(id);
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const wait = ms => new Promise(done => setTimeout(done, ms));

const SEND = '<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 13V3M3.500 7.500L8 3l4.500 4.500"/></svg>';
const scores = rows => `<ul class="scores">${rows.map(([name, note, value]) => `<li><div>${name}<small>${note}</small></div><b>${value}</b></li>`).join('')}</ul>`;
const source = text => `<div class="source">Nguồn: ${text}</div>`;
const TS247 = source('diemthi.tuyensinh247.com');

/* Hội thoại mẫu, số liệu lấy từ data/universities */
const CHATS = {
    ai: {
        title: 'Điểm chuẩn ngành AI',
        ask: 'So sánh điểm chuẩn ngành AI của UET, Bách khoa và NEU',
        steps: ['Tra điểm chuẩn 3 trường', 'Chọn đúng ngành, năm 2026'],
        answer: ['<p>Điểm chuẩn năm 2026, xét điểm thi THPT:</p>',
            scores([['Bách khoa Hà Nội', 'Khoa học dữ liệu và AI', '29.54'], ['UET', 'Trí tuệ nhân tạo', '26.26'], ['Kinh tế Quốc dân', 'Trí tuệ nhân tạo', '25.64']]), TS247],
    },
    fit: {
        title: 'Ngành vừa sức 26 điểm',
        ask: 'Em được 26 điểm A00, muốn học máy tính ở UET',
        steps: ['Lọc ngành của UET, tổ hợp A00', 'So với mức 26 điểm'],
        answer: ['<p>Theo điểm chuẩn năm 2026, 26 điểm đạt các ngành:</p>',
            scores([['Mạng máy tính và truyền thông dữ liệu', 'Vừa bằng điểm chuẩn', '26'], ['Hệ thống thông tin', 'Cao hơn 0.15 điểm', '25.85'], ['Công nghệ thông tin', 'Cao hơn 1 điểm', '25']]), TS247],
    },
    fee: {
        title: 'Học phí NEU, FTU',
        ask: 'Học phí ngành Kinh doanh quốc tế ở NEU và Ngoại thương?',
        steps: ['Tra học phí 2 trường', 'Chọn đúng ngành, năm học 2026-2027'],
        answer: ['<p>Học phí năm học 2026-2027, đơn vị triệu đồng:</p>',
            scores([['Kinh tế Quốc dân', 'Kinh doanh quốc tế', '25.4'], ['Ngoại thương', 'Chương trình tiêu chuẩn, tại Hà Nội', '28 - 32']]), TS247],
    },
    uet: {
        ask: 'Điểm chuẩn các ngành ở UET năm 2026?',
        steps: ['Tra điểm chuẩn của UET'],
        answer: ['<p>Một số ngành, xét điểm thi THPT năm 2026:</p>',
            scores([['Kỹ thuật điều khiển và tự động hoá', 'A00, A01, X06', '27.78'], ['Trí tuệ nhân tạo', 'A00, A01, X06', '26.26'], ['Kỹ thuật Robot', 'A00, A01, X06', '26.05'], ['Công nghệ thông tin', 'A00, A01, X06', '25']]), TS247],
    },
    unsure: {
        ask: 'Em được 25 điểm thì nên học trường nào?',
        steps: [],
        answer: ['<p>Để gợi ý sát hơn, bạn cho mình biết thêm nhé:</p>',
            '<p>Bạn xét tổ hợp nào, ví dụ A00 hay D01?<br>Bạn thích nhóm ngành nào, ví dụ kinh tế, máy tính hay ngôn ngữ?<br>Bạn muốn học ở tỉnh, thành phố nào?</p>'],
    },
    major: {
        ask: 'Em chưa biết nên chọn ngành gì',
        steps: [],
        answer: ['<p>Mình bắt đầu từ điều bạn thích nhé:</p>',
            '<p>Bạn học tốt nhất những môn nào?<br>Bạn thích làm việc với con số, con người hay máy móc?</p>'],
    },
};

/* Diễn một hội thoại; lượt sau huỷ lượt trước */
const runs = new WeakMap();
async function play(chat, { ask, steps, answer }, paused = () => false, instant = false) {
    const run = Symbol();
    runs.set(chat, run);
    const alive = () => runs.get(chat) === run;
    const pause = async ms => {
        if (still || instant) return;
        await wait(ms);
        while (alive() && paused()) await wait(150);
    };
    chat.innerHTML = `<div class="log"></div><div class="composer"><span></span><i>${SEND}</i></div>`;
    const [log, composer] = chat.children, input = composer.firstChild;
    const add = html => { log.insertAdjacentHTML('beforeend', html); log.scrollTop = log.scrollHeight; return log.lastElementChild; };

    if (!still && !instant) {
        await pause(450);
        composer.classList.add('typing');
        for (const letter of ask) {
            if (!alive()) return false;
            input.textContent += letter;
            await pause(24);
        }
        await pause(320);
        composer.classList.add('sent');
        await pause(140);
        if (!alive()) return false;
        composer.className = 'composer';
        input.textContent = '';
    }
    add(`<div class="me">${ask}</div>`);
    if (steps.length) {
        const list = add('<ul class="steps"></ul>');
        for (const step of steps) {
            await pause(350);
            if (!alive()) return false;
            list.insertAdjacentHTML('beforeend', `<li><i></i>${step}</li>`);
            await pause(950);
            list.lastElementChild.className = 'done';
        }
    }
    for (const block of answer) {
        await pause(480);
        if (!alive()) return false;
        add(block);
    }
    await pause(5200);
    return alive();
}

/* Hero: ba hội thoại chạy vòng. Bấm vào đoạn chat ở thanh bên thì mở ngay và dừng vòng */
const HERO = ['ai', 'fit', 'fee'];
let heroPaused = false, heroSeen = true, heroNow = 0, picked = false;
$('sessions').innerHTML = HERO.map(key => `<li><button>${CHATS[key].title}</button></li>`).join('');
$('player').innerHTML = HERO.map(key => `<button class="dot" aria-label="Xem ví dụ: ${CHATS[key].title}"></button>`).join('')
    + (still ? '' : '<button id="toggle"></button>');
const dots = [...document.querySelectorAll('.dot')], sessions = [...$('sessions').querySelectorAll('button')];
const mark = index => [dots, sessions].forEach(list => list.forEach((item, i) => item.setAttribute('aria-current', i === index)));
async function hero(index, instant = false) {
    heroNow = index;
    picked = instant;
    mark(index);
    const finished = await play($('hero-chat'), CHATS[HERO[index]], () => heroPaused || !heroSeen, instant);
    if (finished && !still && !instant) hero((index + 1) % HERO.length);
}
const setPaused = value => {
    heroPaused = value;
    if (still) return;
    $('toggle').setAttribute('aria-label', value ? 'Chạy tiếp minh hoạ' : 'Tạm dừng minh hoạ');
    $('toggle').innerHTML = `<svg width="14" height="14" viewBox="0 0 14 14" fill="#fff">${value ? '<path d="M3 1.500v11l9-5.500z"/>' : '<path d="M2.500 1.500h3v11h-3zM8.500 1.500h3v11h-3z"/>'}</svg>`;
};
const open = index => { setPaused(true); hero(index, true); };
sessions.forEach((button, i) => button.onclick = () => open(i));
dots.forEach((dot, i) => dot.onclick = () => { setPaused(false); hero(i); });
if (!still) $('toggle').onclick = () => {
    setPaused(!heroPaused);
    if (!heroPaused && picked) hero((heroNow + 1) % HERO.length);
};
/* Đoạn chat mới: màn chào với câu gợi ý, bấm vào thì trợ lý trả lời */
$('new-chat').onclick = () => {
    const chat = $('hero-chat');
    runs.set(chat, Symbol());
    setPaused(true);
    picked = true;
    mark(-1);
    chat.innerHTML = `<div class="log"><div class="hello"><img src="/static/img/owl-wave.webp" alt=""><p>Bạn muốn hỏi gì về tuyển sinh?</p>${HERO.map(key => `<button>${CHATS[key].ask}</button>`).join('')}</div></div><div class="composer"><span></span><i>${SEND}</i></div>`;
    chat.querySelectorAll('.hello button').forEach((button, i) => button.onclick = () => { setPaused(false); hero(i); });
};
setPaused(false);
const heroWatch = new IntersectionObserver(([entry]) => heroSeen = entry.isIntersecting);
heroWatch.observe($('hero-chat'));
hero(0);

/* Cụm từ tự đổi trong tiêu đề */
const WORDS = ['điểm chuẩn', 'học phí', 'ngành học', 'tổ hợp môn'];
const pill = $('pill');
async function words() {
    await document.fonts.ready;
    for (let i = 1; ; i++) {
        await wait(2600);
        if (heroPaused || !heroSeen) { i--; continue; }
        const from = pill.offsetWidth;
        pill.firstChild.className = 'out';
        await wait(210);
        pill.innerHTML = `<span class="in">${WORDS[i % WORDS.length]}</span>`;
        pill.style.width = 'auto';
        const to = pill.offsetWidth;
        pill.style.width = from + 'px';
        pill.offsetWidth;
        pill.style.width = to + 'px';
        await wait(600);
        pill.style.width = '';
    }
}
if (!still) words();

/* Vai trò */
const icon = path => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
const ROLES = [
    ['Học sinh lớp 12', icon('<path d="M2 9l10-5 10 5-10 5zM6 11.500V16c3 2.500 9 2.500 12 0v-4.500M22 9v5"/>'), [['Xem điểm chuẩn từng ngành', 'uet'], ['Tìm ngành vừa với điểm', 'fit'], ['So sánh nhiều trường', 'ai']]],
    ['Phụ huynh', icon('<circle cx="8" cy="8" r="3.500"/><circle cx="17" cy="10" r="2.500"/><path d="M2 20c0-4 2.500-6 6-6s6 2 6 6M16 15c3.500 0 5.500 1.500 5.500 5"/>'), [['So học phí các trường', 'fee'], ['Xem mức điểm của trường con thích', 'uet']]],
    ['Chưa biết chọn gì', icon('<circle cx="12" cy="12" r="9"/><path d="M15.500 8.500l-2 5-5 2 2-5z"/>'), [['Mới chỉ có điểm thi', 'unsure'], ['Chưa có ngành yêu thích', 'major']]],
];
$('roles').innerHTML = ROLES.map(([name, art, tasks], r) => `
    <div class="role"><button aria-expanded="false" data-r="${r}">${art}${name}</button>
    <div class="tasks"><ul>${tasks.map(([label], t) => `<li><button aria-pressed="false" data-r="${r}" data-t="${t}">${label}</button></li>`).join('')}</ul></div></div>`).join('');
function pick(r, t = 0) {
    document.querySelectorAll('.role').forEach((role, i) => {
        role.classList.toggle('on', i === r);
        role.firstElementChild.setAttribute('aria-expanded', i === r);
        role.querySelectorAll('li button').forEach((task, j) => task.setAttribute('aria-pressed', i === r && j === t));
    });
    play($('role-chat'), CHATS[ROLES[r][2][t][1]]);
}
$('roles').onclick = event => {
    const button = event.target.closest('button');
    if (button) pick(+button.dataset.r, +(button.dataset.t ?? 0));
};
pick(0);
/* Diễn lại từ đầu khi người xem cuộn tới */
const roleWatch = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    roleWatch.disconnect();
    if (!still) pick(0);
}, { threshold: .4 });
roleWatch.observe($('role-chat'));

/* Demo trong chồng card */
const NODES = [['Điểm chuẩn', 92, 62], ['Học phí', 468, 62], ['Ngành học', 92, 278], ['Tuyển sinh', 468, 278]];
$('map').innerHTML = '<circle class="halo" cx="280" cy="170" r="160"/><circle class="halo" cx="280" cy="170" r="108"/>'
    + NODES.map(([name, x, y]) => {
        const path = `M280 170Q${(280 + x) / 2} ${y} ${x} ${y}`;
        return `<path class="wire" d="${path}"/><path class="flow" d="${path}"/><g class="node"><rect x="${x - 80}" y="${y - 28}" width="160" height="56" rx="28"/><text x="${x}" y="${y}">${name}</text></g>`;
    }).join('')
    + '<circle cx="280" cy="170" r="66" fill="#fff"/><image href="/static/img/logo.svg" x="226" y="116" width="108" height="108"/>';
$('reply-demo').innerHTML = ['<p>Ngành Trí tuệ nhân tạo của UET, năm 2026:</p>',
    scores([['Điểm chuẩn', 'Xét điểm thi THPT', '26.26'], ['Học phí', 'Triệu đồng, năm học 2026-2027', '36']]), TS247]
    .map((block, i) => block.replace('>', ` style="--d:${i * .7}s">`)).join('');
[...$('stack').children].forEach((card, i) => card.style.setProperty('--i', i));

/* Màn ghim. Vị trí tính theo phần trăm bề ngang, bề cao màn hình: [chữ, ghi chú, x, y, góc nghiêng] */
const PAPERS = [
    ['Điểm chuẩn', 'Trang của trường', -31, -10, -9], ['Học phí', 'Mỗi năm một khác', 30, -12, 8],
    ['Đề án tuyển sinh', 'File PDF dài', -36, 12, 7], ['Tổ hợp môn', 'A00, A01, X06', 35, 9, -11],
    ['Bảng điểm năm ngoái', 'Số liệu đã cũ', -24, 30, -6], ['Bài đăng trên mạng', 'Không rõ nguồn', 25, 31, 10],
    ['Chỉ tiêu', 'Từng ngành', -14, 13, 12], ['Ghi chú của mình', 'Còn thiếu vài trường', 15, 14, -7],
];
$('papers').innerHTML = PAPERS.map(([name, note]) => `<div class="paper"><b>${name}</b><small>${note}</small></div>`).join('');
$('result').innerHTML = `<h3>So sánh ngành máy tính</h3>${scores([['Công nghệ thông tin', 'UET, học phí 44 triệu/năm', '25'], ['Trí tuệ nhân tạo', 'UET, học phí 36 triệu/năm', '26.26'], ['Công nghệ thông tin', 'NEU, học phí 26 triệu/năm', '25.68']])}<div class="source">Điểm chuẩn 2026, học phí 2026-2027</div>`;
const papers = [...$('papers').children], glow = document.querySelector('.glow'), ring = document.querySelector('.ring');
const clamp = value => Math.min(1, Math.max(0, value));
const part = (value, from, to) => clamp((value - from) / (to - from));
const ease = value => 1 - (1 - value) ** 3;
const mix = (from, to, value) => from + (to - from) * value;
function drawStory(p) {
    const W = innerWidth, H = document.querySelector('.pin').offsetHeight, wide = W > 1000;
    papers.forEach((paper, i) => {
        const [, , px, py, turn] = PAPERS[i];
        const fall = ease(part(p, i * .022, .2 + i * .022)), suck = part(p, .42 + i * .008, .55 + i * .008) ** 2, out = ease(part(p, .64, .82));
        const messX = px * W / 100 * (wide ? 1 : .86), messY = py * H / 100;
        let x = mix(messX, 0, suck), y = mix(mix(-H * .95, messY, fall), 0, suck), scale = mix(1, .15, suck), angle = mix(mix(turn * 5, turn, fall), turn * 14, suck), alpha = fall ? 1 - part(suck, .75, 1) : 0;
        if (out && wide) {
            const side = i % 2 ? 1 : -1, row = i >> 1;
            x = mix(0, side * Math.min(W * .36, 370), out);
            y = mix(0, (row - 1.5) * 92, out);
            scale = mix(.15, .94, out);
            angle = 0;
            alpha = out;
        }
        paper.style.transform = `translate(${x}px, ${y}px) rotate(${angle}deg) scale(${scale})`;
        paper.style.opacity = alpha;
    });
    const wake = part(p, .42, .58), show = ease(part(p, .6, .78));
    const owl = $('owl'), panel = $('result');
    owl.classList.toggle('sad', p < .5);
    const shake = p > .24 && p < .5 ? Math.sin(p * 260) * 3 : 0;
    owl.style.transform = `translate(${mix(0, Math.min(W * .5 - 74, 215), show)}px, ${mix(0, -panel.offsetHeight / 2 - 26, show)}px) rotate(${shake + mix(0, 8, show)}deg) scale(${mix((wide ? 1 : .7) * (1 + Math.sin(wake * Math.PI) * .25), wide ? .62 : .54, show)})`;
    panel.style.transform = `translate(-50%, -50%) scale(${mix(.3, 1, show)})`;
    panel.style.opacity = part(show, 0, .5);
    glow.style.transform = `scale(${mix(.2, 1.1, wake)})`;
    glow.style.opacity = wake * mix(1, .45, show);
    ring.style.transform = `scale(${mix(.8, 4.2, part(p, .53, .7))})`;
    ring.style.opacity = part(p, .53, .55) * (1 - part(p, .58, .7));
    const swap = part(p, .5, .62);
    $('mess').style.opacity = 1 - part(swap, 0, .5);
    $('mess').style.transform = `translateY(${-40 * swap}px)`;
    $('tidy').style.opacity = part(swap, .5, 1);
    $('tidy').style.transform = `translateY(${40 * (1 - swap)}px)`;
}

/* Mọi chuyển động theo cuộn chạy chung một vòng, tự ngừng khi đã tới đích */
const cards = [...$('stack').children], tiles = [...document.querySelectorAll('.card')], glides = new WeakMap(), floats = [...document.querySelectorAll('.float')];
const mouse = { x: 0, y: 0, nowX: 0, nowY: 0 };
let storyNow = 0, frame = 0;
function draw() {
    frame = 0;
    const H = innerHeight;
    $('nav').classList.toggle('solid', scrollY > 60);
    if (still) return;
    mouse.nowX += (mouse.x - mouse.nowX) * .1;
    mouse.nowY += (mouse.y - mouse.nowY) * .1;
    let moving = Math.abs(mouse.x - mouse.nowX) + Math.abs(mouse.y - mouse.nowY) > .004;

    if (scrollY < H * 1.4) {
        const away = scrollY / H;
        floats.forEach(item => {
            const depth = +item.dataset.depth;
            item.style.transform = `translate(${mouse.nowX * depth}px, ${mouse.nowY * depth - away * depth * 3}px)`;
        });
        $('dots').style.transform = `translateY(${scrollY * .25}px)`;
        if (innerWidth > 1000) {
            $('pitch').style.transform = `translateY(${scrollY * .18}px)`;
            $('pitch').style.opacity = 1 - part(away, .3, .75);
        }
    }

    /* Chồng card: card nào bị đè thì thu nhỏ và tối dần, có quán tính nên trông như lướt */
    const wide = innerWidth > 1000;
    const glide = (item, target) => {
        const now = glides.get(item) ?? target, next = now + (target - now) * .13;
        if (Math.abs(target - next) > .0006) moving = true;
        glides.set(item, next);
        return next;
    };
    [cards, wide ? [] : tiles].forEach(pile => pile.forEach((card, i) => {
        const pinned = getComputedStyle(card).position === 'sticky', bottom = card.getBoundingClientRect().top + card.offsetHeight;
        const covered = pile.slice(i + 1).reduce((sum, other) => sum + part(bottom - other.getBoundingClientRect().top, 0, card.offsetHeight * .95), 0);
        const depth = glide(card, pinned ? covered : 0), face = card.matches('.card') ? card : card.firstElementChild;
        face.style.transform = `scale(${1 - depth * .05})`;
        face.style.filter = depth > .01 ? `brightness(${1 - Math.min(depth, 1.5) * .13})` : '';
    }));
    /* Ba card tính năng: từ một bộ bài tách ra ba cột */
    if (wide) {
        const deck = tiles[0].parentElement, top = deck.getBoundingClientRect().top;
        if (top < H * 1.3 && top > -deck.offsetHeight * 1.5) {
            const open = ease(glide(deck, part(H * .92 - top, 0, H * .62)));
            tiles.forEach((card, i) => {
                const side = i - 1, shut = 1 - open;
                card.style.transform = `translate(${-side * (card.offsetWidth + 24) * shut + side * 34 * shut}px, ${(60 + Math.abs(side) * 14) * shut}px) rotate(${side * 7 * shut}deg) scale(${1 - shut * .08})`;
                card.style.filter = '';
                card.style.zIndex = 2 - Math.abs(side);
            });
        }
    }

    const story = $('story').getBoundingClientRect();
    if (story.top < H && story.bottom > 0) {
        const target = clamp((H * .35 - story.top) / (story.height - H * .8));
        storyNow += (target - storyNow) * .14;
        if (Math.abs(target - storyNow) > .0004) moving = true; else storyNow = target;
        drawStory(storyNow);
    }

    const panel = $('peek').getBoundingClientRect();
    if (panel.top < H && panel.bottom > 0) $('peek').style.transform = `translate(${mouse.nowX * 14}px, ${mouse.nowY * 10}px) rotate(${mouse.nowX * 14}deg)`;
    if (moving) redraw();
}
const redraw = () => { frame ||= requestAnimationFrame(draw); };
addEventListener('scroll', redraw, { passive: true });
addEventListener('resize', redraw);
if (matchMedia('(hover: hover)').matches) addEventListener('pointermove', event => {
    mouse.x = event.clientX / innerWidth * 2 - 1;
    mouse.y = event.clientY / innerHeight * 2 - 1;
    redraw();
}, { passive: true });
drawStory(still ? 1 : 0);
tiles.forEach((card, i) => card.style.setProperty('--n', i));
draw();

/* Tiêu đề hiện từng từ, khối trồi lên, số đếm tăng khi cuộn tới */
document.querySelectorAll('.head h2, .data h2, .panel h2, .cta h2').forEach(title => {
    title.innerHTML = title.textContent.trim().split(/\s+/).map((word, i) => `<span class="word" style="--n:${i}">${word}</span>`).join(' ');
});
document.querySelectorAll('.cards, .facts').forEach(group => [...group.children].forEach((item, i) => item.style.setProperty('--n', i)));
function count(item) {
    const end = +item.dataset.count, from = end > 2000 ? end - 12 : 0, start = performance.now();
    const tick = now => {
        const t = clamp((now - start) / 1400);
        item.textContent = Math.round(mix(from, end, ease(t)));
        if (t < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
}
const reveal = new IntersectionObserver(entries => entries.forEach(({ target, isIntersecting }) => {
    if (!isIntersecting) return;
    reveal.unobserve(target);
    target.classList.add('in');
    if (!still) target.querySelectorAll('[data-count]').forEach(count);
}), { threshold: .15 });
document.querySelectorAll('.lift, h2:has(.word)').forEach(item => reveal.observe(item));

/* Dải câu hỏi mẫu; mỗi hàng lặp hai lần để chạy liền mạch */
const ASKS = [
    ['Điểm chuẩn UET năm 2026?', 'Ngành nào xét tổ hợp A00 ở Hà Nội?', 'Học phí Bách khoa một năm bao nhiêu?', 'Em được 24 điểm D01, học gì hợp?', 'Trường nào ở Đà Nẵng có ngành Marketing?', 'Đánh giá năng lực là gì?', 'So sánh NEU với Ngoại thương', 'Hồ sơ xét tuyển cần những gì?'],
    ['Ngành AI học những môn nào?', 'Trường nào miễn học phí?', 'Chỉ tiêu ngành Khoa học máy tính?', 'Có học bổng cho tân sinh viên không?', 'Trường Y ở miền Trung lấy bao nhiêu điểm?', 'Ngành CNTT có tốt không?', 'Cao đẳng nào ở Hà Nội dạy điều dưỡng?', 'X06 gồm những môn gì?'],
];
$('belt').innerHTML = ASKS.map(row => `<ul>${[0, 1].map(copy => row.map(ask => `<li${copy ? ' aria-hidden="true"' : ''}>${ask}</li>`).join('')).join('')}</ul>`).join('');
$('orbit').innerHTML = ['A00', 'D01', 'B00', 'C00', 'X06'].map((code, i) => `<span style="--a:${i * 72}deg"><i>${code}</i></span>`).join('');

/* Viên nền trượt trong menu */
const links = [...$('links').querySelectorAll('a')], glider = $('glider');
let hovered = null, current = null;
function slide() {
    const link = hovered ?? current;
    if (link) {
        const hidden = glider.style.opacity !== '1';
        if (hidden) glider.style.transition = 'opacity .25s'; // Vừa hiện ra thì đứng đúng chỗ, không trượt từ mép vào
        glider.style.transform = `translateX(${link.offsetLeft}px)`;
        glider.style.width = `${link.offsetWidth}px`;
        if (hidden) glider.offsetWidth;
        glider.style.transition = '';
    }
    glider.style.opacity = link ? '1' : '0';
}
links.forEach(link => {
    link.addEventListener('pointerenter', () => { hovered = link; slide(); });
    link.addEventListener('focus', () => { hovered = link; slide(); });
    link.addEventListener('blur', () => { hovered = null; slide(); });
});
$('links').addEventListener('pointerleave', () => { hovered = null; slide(); });
function markSection() {
    const found = links.findLast(link => document.querySelector(link.hash).getBoundingClientRect().top < innerHeight * .4) ?? null;
    if (found === current) return;
    current = found;
    slide();
}
addEventListener('scroll', markSection, { passive: true });
addEventListener('resize', slide);
document.fonts.ready.then(() => { markSection(); slide(); });

/* Menu trên điện thoại */
const nav = $('nav'), menu = $('menu');
const toggleMenu = open => {
    nav.classList.toggle('open', open);
    menu.setAttribute('aria-expanded', open);
    menu.setAttribute('aria-label', open ? 'Đóng menu' : 'Mở menu');
};
menu.onclick = () => toggleMenu(!nav.classList.contains('open'));
document.addEventListener('click', event => {
    if (event.target.closest('.nav a') || !event.target.closest('.nav')) toggleMenu(false);
});
document.addEventListener('keydown', event => { if (event.key === 'Escape') toggleMenu(false); });

/* Hỏi đáp */
const FAQ = [
    ['Dữ liệu lấy từ đâu?', 'Điểm chuẩn và thông tin tuyển sinh được tổng hợp từ các trang tuyển sinh và trang của trường. Khi cần thông tin mới hơn, trợ lý tìm trực tiếp trên web.'],
    ['Có tra được trường ngoài Hà Nội không?', 'Có. Kho dữ liệu có các trường đại học trên cả nước. Riêng cao đẳng và trung cấp hiện mới có các trường ở Hà Nội.'],
    ['Trợ lý có thể trả lời sai không?', 'Có thể, vì câu trả lời do AI tạo. Hãy mở nguồn đi kèm và đối chiếu với thông báo của trường trước khi quyết định.'],
    ['Có cần tài khoản không?', 'Có. Tài khoản giúp lưu các đoạn chat để bạn xem lại. Bạn có thể xoá tài khoản bất cứ lúc nào.'],
    ['Có chọn được mô hình AI không?', 'Có. Nút cạnh ô nhập câu hỏi cho bạn đổi mô hình trả lời.'],
];
$('faq').innerHTML = FAQ.map(([question, answer], i) => `<details name="faq"${i ? '' : ' open'}><summary>${question}<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 7.500l5 5 5-5"/></svg></summary><p>${answer}</p></details>`).join('');

/* Ô tổ hợp môn ở banner cuối */
const BLOCKS = ['A00', 'D01', 'B00', 'C00', 'A01', 'D07', 'X06', 'A02', 'C01', 'B03'];
$('tiles').innerHTML = Array.from({ length: 160 }, (_, i) => {
    const lit = i * 7 % 11 === 0;
    return `<span${lit ? ` class="lit" style="animation-delay:${i * 13 % 60 / 10}s"` : ''}>${i * 5 % 3 === 0 || lit ? BLOCKS[i * 3 % 10] : ''}</span>`;
}).join('');
