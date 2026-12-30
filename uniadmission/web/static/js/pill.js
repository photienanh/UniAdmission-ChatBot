// Viên vàng trong tiêu đề: cụm từ cũ trượt lên, viên co giãn theo cụm từ mới
const WORDS = ['điểm chuẩn', 'học phí', 'ngành học', 'tổ hợp môn'];
const wait = ms => new Promise(done => setTimeout(done, ms));

// `pill` có sẵn một <span> chứa cụm từ đầu tiên. paused() trả về true thì tạm ngừng đổi
export async function rotateWords(pill, paused) {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    await document.fonts.ready;
    for (let i = 1; ; i++) {
        await wait(2600);
        if (paused()) { i--; continue; }
        const from = pill.offsetWidth;
        pill.firstChild.className = 'out';
        await wait(210);
        pill.innerHTML = `<span class="in">${WORDS[i % WORDS.length]}</span>`;
        pill.style.width = 'auto';
        const to = pill.offsetWidth;
        pill.style.width = `${from}px`;
        pill.offsetWidth; // Để chiều rộng chuyển động từ giá trị cũ
        pill.style.width = `${to}px`;
        await wait(600);
        pill.style.width = '';
    }
}
