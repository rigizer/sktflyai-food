(() => {
'use strict';

const config = document.currentScript.dataset;
let csrfToken = config.csrfToken;

const MEALS = [['breakfast', '아침'], ['lunch', '점심'], ['dinner', '저녁']];
const LABEL = Object.fromEntries(MEALS);
const SAVE_ERROR = '저장에 실패했습니다. 잠시 후 다시 시도해 주세요.';
const SESSION_EXPIRED = '로그인이 풀렸습니다. 이 화면은 그대로 두고 새 탭에서 로그인한 뒤 다시 저장해 주세요.';
const UNSURE = '저장됐는지 확인하지 못했습니다. 다시 저장해 주세요.';
const TIMEOUT = 60000;

const $ = id => document.getElementById(id);
const wide = matchMedia('(min-width: 992px)');

/* ----- 날짜. 모두 YYYY-MM-DD 글자로 다룬다 ----- */
// 서버와 접속 기기의 시간대와 관계없이 한국 시간(UTC+9)의 오늘
const getToday = () => new Date(Date.now() + 9 * 60 * 60 * 1000).toISOString().slice(0, 10);
const addDays = (iso, n) => new Date(Date.parse(iso) + n * 864e5).toISOString().slice(0, 10);
const weekday = iso => new Date(iso).getUTCDay();
const isWeekend = iso => [0, 6].includes(weekday(iso));
const dayName = iso => '일월화수목금토'[weekday(iso)];
const mondayOf = iso => addDays(iso, -((weekday(iso) + 6) % 7));
const dots = iso => iso.replace(/-/g, '.');
const shortDay = iso => `${+iso.slice(5, 7)}월 ${+iso.slice(8)}일 (${dayName(iso)})`;

const el = (tag, className, text) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
};
const button = (className, text, onClick) => {
    const element = el('button', className, text);
    element.type = 'button';
    element.addEventListener('click', onClick);
    return element;
};

/* ----- 상태 ----- */
let viewDate = config.date || getToday();
let weekend = isWeekend(viewDate);
let editKey = null;
let focusKey = null;
let saving = false;
let loading = false;
let loadFailed = false;
let leaving = false;
let loadId = 0;
let recentId = 0;
// '날짜|끼니' -> { saved, draft, state, error, unsure }. 불러온 칸만 들어 있다
// unsure는 저장됐는지 알 수 없는 칸. 다시 저장할 때까지 저장 안 한 칸으로 남긴다
const cells = new Map();

// 줄바꿈 종류와 줄 끝 공백만 다른 메뉴는 같은 메뉴로 본다. '-'는 미등록 표시다
const clean = text => {
    const result = (text || '').replace(/\\n|\r\n?/g, '\n').split('\n').map(line => line.trimEnd()).join('\n').trim();
    return result === '-' ? '' : result;
};
const isEdited = cell => clean(cell.draft) !== cell.saved;
const isDirty = cell => !!cell.unsure || isEdited(cell);
const splitKey = key => key.split('|');
const weekDays = () => Array.from({ length: weekend ? 7 : 5 }, (_, i) => addDays(mondayOf(viewDate), i));
const order = () => weekDays().flatMap(date => MEALS.map(([type]) => `${date}|${type}`));
const dirtyKeys = () => [...cells.keys()].filter(key => isDirty(cells.get(key))).sort((a, b) => a.localeCompare(b));
const nameOf = key => `${shortDay(splitKey(key)[0])} ${LABEL[splitKey(key)[1]]}`;
const cellEl = key => document.querySelector(`${wide.matches ? '#week-body' : '#day-list'} [data-key="${key}"]`);
const editor = () => document.querySelector('.cell textarea');

/* ----- 서버 ----- */
const request = (url, options) => fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(TIMEOUT), ...options });

async function fetchMenus(viewDates) {
    const menus = {};
    await Promise.all(viewDates.map(async date => {
        const response = await request(`/api/get_menu_data?view_date=${date}`);
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        const data = await response.json();
        if (data.view_date !== date) throw new Error('Unexpected date');
        Object.assign(menus, data.weekly_menu, { [date]: data.today_menu });
    }));
    return menus;
}

const postMeal = (key, menu) => request('/api/save_meal', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
    body: JSON.stringify({ meal_date: splitKey(key)[0], meal_type: splitKey(key)[1], menu }),
});

// 저장하면 null, 못 하면 { message, expired, unsure }. 응답을 제대로 받지 못했으면 unsure
async function saveMeal(key, menu) {
    try {
        let response = await postMeal(key, menu);
        if (response.status === 403) {
            // 다른 탭에서 다시 로그인하면 토큰이 바뀌므로 새로 받아 한 번만 다시 보낸다
            const tokenResponse = await request('/api/csrf_token');
            if (tokenResponse.ok) {
                csrfToken = (await tokenResponse.json()).csrf_token;
                response = await postMeal(key, menu);
            }
        }
        if (response.status === 401) return { message: '로그인이 풀려 저장하지 못했습니다.', expired: true };
        const data = await response.json();
        return data.status === 'success' ? null : { message: data.message || SAVE_ERROR, unsure: response.status >= 500 };
    } catch (error) {
        console.error('Error saving meal:', error);
        return { message: SAVE_ERROR, unsure: true };
    }
}

// 저장됐는지 알 수 없는 칸을 DB에 있는 내용과 맞춘다. 보낸 내용이 저장돼 있으면 true
async function checkSaved(key, menu) {
    const cell = cells.get(key), [date, type] = splitKey(key);
    try {
        cell.saved = clean((await fetchMenus([date]))[date][type]);
        cell.unsure = false;
        return cell.saved === menu;
    } catch (error) {
        console.error('Error checking meal:', error);
        cell.unsure = true;
        return false;
    }
}

/* ----- 그리기. 메뉴는 항상 글자로만 넣는다 ----- */
const createMenu = text => {
    if (/\n\s*\n/.test(text)) return el('p', 'menu-note', text); // 빈 줄로 문단을 나눈 안내 글은 그대로 표시
    const items = text.split('\n').map(item => item.trim()).filter(Boolean);
    if (items.length === 1 && items[0] === '미운영') return el('span', 'no-menu', items[0]);
    const list = el('ul', 'menu-list');
    list.append(...items.map(item => el('li', '', item)));
    return list;
};

const fit = textarea => {
    textarea.style.height = 'auto';
    textarea.style.height = `${textarea.scrollHeight + 4}px`;
};

function createState(cell) {
    if (cell.state === 'saving') return el('span', 'state busy', '저장 중…');
    if (cell.state === 'failed') return el('span', 'state bad', cell.error);
    if (cell.unsure) return el('span', 'state bad', UNSURE);
    if (isDirty(cell)) return el('span', 'state', clean(cell.draft) ? '저장 안 함' : '저장 안 함 (메뉴 비움)');
    return el('span', 'state', cell.state === 'saved' ? '✓ 저장됨' : '');
}

function paint(key) {
    const box = cellEl(key), cell = cells.get(key);
    if (!box || !cell) return;
    const text = clean(cell.draft), dirty = isDirty(cell), editing = key === editKey;
    box.className = ['cell', !text && 'empty', dirty && 'dirty', cell.state === 'failed' && 'failed', editing && 'editing'].filter(Boolean).join(' ');

    if (!editing) {
        box.replaceChildren(text ? createMenu(text) : el('span', 'add', '+ 메뉴 입력'), createState(cell));
        return;
    }
    if (box.querySelector('textarea')) {
        // 입력 중인 칸은 다시 만들지 않는다. 한글 조합이 끊기지 않게 상태만 바꾼다
        box.querySelector('.state').replaceWith(createState(cell));
        box.querySelector('.undo').hidden = !isEdited(cell);
        return;
    }
    const textarea = el('textarea');
    textarea.value = text;
    textarea.placeholder = '한 줄에 하나씩\n첫 줄은 대표 메뉴';
    textarea.setAttribute('aria-label', `${nameOf(key)} 메뉴`);
    textarea.addEventListener('input', () => { setDraft(key, textarea.value); fit(textarea); });
    const undo = button('nav-btn undo', '되돌리기', () => {
        textarea.value = cell.saved;
        setDraft(key, cell.saved);
        fit(textarea);
        textarea.focus();
    });
    undo.hidden = !isEdited(cell);
    const foot = el('div', 'cell-foot');
    foot.append(createState(cell), undo);
    box.replaceChildren(textarea, foot);
    fit(textarea);
}

function paintBar() {
    document.body.classList.toggle('editing-now', !!editKey);
    const dirty = dirtyKeys();
    const failed = dirty.filter(key => cells.get(key).state === 'failed').length;
    const empty = order().filter(key => cells.has(key) && !clean(cells.get(key).draft)).length;
    $('next-empty').textContent = empty ? `빈 칸 ${empty}개` : '빈 칸 없음';
    $('next-empty').disabled = !empty;
    $('dirty-count').textContent = dirty.length ? `저장 안 한 칸 ${dirty.length}개` : '저장할 내용 없음';
    $('save').textContent = saving ? '저장 중…' : !dirty.length ? '저장'
        : failed === dirty.length ? `실패한 ${failed}칸 다시 저장` : `${dirty.length}칸 저장`;
    $('revert-all').hidden = !dirty.length;
    $('revert-all').disabled = saving;
    document.querySelectorAll('[data-move], .picker, .weekend').forEach(control => { control.disabled = saving; });
    paintStrip();
}

function paintStrip() {
    const strip = $('day-strip'), today = getToday(), focused = [...strip.children].indexOf(document.activeElement);
    strip.style.setProperty('--days', weekDays().length);
    strip.replaceChildren(...weekDays().map(date => {
        const item = button('', dayName(date) + (date === today ? ' 오늘' : ''), () => {
            closeEdit();
            viewDate = date;
            draw();
        });
        if (date === viewDate) item.setAttribute('aria-current', 'date');
        item.append(el('b', '', +date.slice(8)));
        const list = MEALS.map(([type]) => cells.get(`${date}|${type}`)).filter(Boolean);
        if (list.length) {
            const failed = list.filter(cell => cell.state === 'failed').length;
            const dirty = list.filter(isDirty).length;
            const empty = list.filter(cell => !clean(cell.draft)).length;
            item.append(failed ? el('small', 'bad', `실패 ${failed}`) : dirty ? el('small', '', `미저장 ${dirty}`)
                : empty ? el('small', '', `빈 칸 ${empty}`) : el('small', 'sub', '등록됨'));
        }
        return item;
    }));
    if (focused >= 0) strip.children[focused]?.focus();
}

function drawTitle() {
    const list = weekDays();
    $('week-title').textContent = `${dots(list[0])} ~ ${dots(list.at(-1))}`;
    $('day-title').textContent = `${viewDate.slice(0, 4)}년 ${shortDay(viewDate)}`;
    if (viewDate === getToday()) $('day-title').append(el('span', 'today-text', '오늘'));
    document.querySelectorAll('.picker').forEach(picker => { picker.value = viewDate; });
    document.querySelectorAll('.weekend').forEach(toggle => toggle.setAttribute('aria-pressed', weekend));
    $('view-link').search = `?view_date=${viewDate}`;
}

function draw() {
    drawTitle();
    $('load-fail').hidden = !loadFailed;
    for (const id of ['week-wrap', 'day-list', 'day-strip', 'save-bar']) $(id).hidden = loadFailed;
    if (loadFailed) return;

    const list = weekDays(), keys = order(), today = getToday();
    if (!keys.includes(focusKey)) focusKey = keys.find(key => cells.has(key) && !clean(cells.get(key).draft)) || keys[0];

    $('week-cols').replaceChildren(el('col', 'meal-col'), ...list.map(() => el('col')));
    const head = el('tr');
    head.append(el('td'), ...list.map(date => {
        const th = el('th'), name = el('span', 'day', dayName(date));
        th.scope = 'col';
        if (date === today) name.append(' ', el('span', 'today-badge', '오늘'));
        th.append(name, el('span', 'date', dots(date)));
        return th;
    }));
    $('week-head').replaceChildren(head);
    $('week-body').replaceChildren(...MEALS.map(([type, label]) => {
        const row = el('tr'), th = el('th', '', label);
        th.scope = 'row';
        row.append(th, ...list.map(date => {
            const td = el('td', 'cell');
            td.dataset.key = `${date}|${type}`;
            td.setAttribute('role', 'gridcell');
            td.tabIndex = td.dataset.key === focusKey ? 0 : -1;
            return td;
        }));
        return row;
    }));
    const todayIndex = list.indexOf(today);
    $('today-frame').hidden = todayIndex < 0;
    $('today-frame').style.setProperty('--day-index', todayIndex);
    $('today-frame').style.setProperty('--day-col', `calc((100% - var(--meal-col)) / ${list.length})`);

    $('day-list').replaceChildren(...MEALS.map(([type, label]) => {
        const key = `${viewDate}|${type}`, row = el('div'), dt = el('dt', '', label), dd = el('dd', 'cell');
        const edit = button('', '수정', () => openEdit(key));
        edit.dataset.edit = key;
        edit.setAttribute('aria-label', `${label} 수정`);
        dt.append(edit);
        dd.dataset.key = key;
        row.append(dt, dd);
        return row;
    }));
    keys.forEach(paint);
    paintBar();
}

async function drawRecent() {
    const id = ++recentId;
    let items;
    try {
        const response = await request('/api/get_recent_meals');
        if (response.status === 401) say(SESSION_EXPIRED, true, true);
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        items = (await response.json()).map(meal => {
            const item = el('li');
            // 예전 메뉴에 있을 수 있는 <br>도 줄바꿈으로 보고 한 줄로 잇는다
            const menu = clean(meal.menu).split(/\n|<br\s*\/?>/i).map(line => line.trim()).filter(Boolean).join(' · ');
            const open = button('', undefined, event => {
                event.stopPropagation();
                goTo(meal.meal_date, `${meal.meal_date}|${meal.meal_type}`);
            });
            open.append(el('b', '', `${dots(meal.meal_date)} (${dayName(meal.meal_date)})`),
                el('span', '', LABEL[meal.meal_type]), el('span', 'menu', menu || '(비움)'));
            item.append(open);
            return item;
        });
    } catch (error) {
        console.error('Error fetching recent meals:', error);
        items = [el('li', 'recent-fail', '최근 메뉴를 불러오지 못했습니다.')];
    }
    if (id === recentId) $('recent').replaceChildren(...items);
}

function say(text, bad = false, login = false) {
    $('message').textContent = text;
    $('message').className = bad ? 'bad' : '';
    if (login) {
        const link = el('a', '', '새 탭에서 로그인');
        link.href = '/login';
        link.target = '_blank';
        link.rel = 'noopener';
        $('message').append(' ', link);
    }
}

/* ----- 편집 ----- */
function setDraft(key, value) {
    const cell = cells.get(key);
    cell.draft = value;
    if (cell.state !== 'saving') cell.state = '';
    paint(key);
    paintBar();
}

// 입력 이벤트보다 먼저 이동이나 저장을 해도 화면에 보이는 글자를 그대로 쓴다
function flush() {
    const textarea = editor();
    if (editKey && textarea && textarea.value !== cells.get(editKey).draft
        && clean(textarea.value) !== clean(cells.get(editKey).draft)) setDraft(editKey, textarea.value);
}

function focusCell(key) {
    if (!wide.matches) {
        document.querySelector(`[data-edit="${key}"]`)?.focus();
        return;
    }
    const old = cellEl(focusKey), box = cellEl(key);
    if (old) old.tabIndex = -1;
    focusKey = key;
    if (box) {
        box.tabIndex = 0;
        box.focus();
    }
}

function openEdit(key) {
    if (loading || loadFailed || !cells.has(key)) return;
    if (key === editKey) {
        editor()?.focus();
        return;
    }
    closeEdit();
    if (!wide.matches && viewDate !== splitKey(key)[0]) {
        viewDate = splitKey(key)[0];
        draw();
    }
    const box = cellEl(key);
    if (!box) return;
    if (wide.matches) {
        const old = cellEl(focusKey);
        if (old) old.tabIndex = -1;
        box.tabIndex = 0;
    }
    focusKey = key;
    editKey = key;
    paint(key);
    paintBar();
    const textarea = editor();
    textarea.focus({ preventScroll: true });
    textarea.setSelectionRange(textarea.value.length, textarea.value.length);
    reveal();
}

// 아래에 붙은 저장 줄이나 화면 키보드에 가리지 않게 편집 중인 칸을 보이는 곳으로 옮긴다
function reveal() {
    if (!editKey) return;
    const box = cellEl(editKey).getBoundingClientRect();
    const bottom = (window.visualViewport?.height ?? innerHeight) - $('save-bar').offsetHeight - 8;
    if (box.bottom > bottom) scrollBy(0, Math.min(box.bottom - bottom, box.top - 8));
    else if (box.top < 8) scrollBy(0, box.top - 8);
}

function closeEdit() {
    if (!editKey) return;
    flush();
    const key = editKey;
    editKey = null;
    paint(key);
    paintBar();
}

function step(by) {
    const key = editKey, keys = order(), next = keys[keys.indexOf(key) + by];
    if (next) {
        openEdit(next);
        return;
    }
    closeEdit();
    if (by > 0) $('save').focus();
    else focusCell(key);
}

/* ----- 저장. 바뀐 칸만 보내고, 실패한 칸의 입력은 그대로 둔다 ----- */
async function save() {
    flush();
    if (saving) return;
    const keys = dirtyKeys();
    if (!keys.length) {
        say('바뀐 칸이 없습니다.');
        return;
    }
    saving = true;
    say('');
    keys.forEach(key => {
        Object.assign(cells.get(key), { state: 'saving', error: '' });
        paint(key);
    });
    paintBar();

    let failed = 0, expired = false;
    const queue = [...keys];
    const worker = async () => {
        while (queue.length) {
            const key = queue.shift(), cell = cells.get(key), menu = clean(cell.draft);
            const error = await saveMeal(key, menu);
            if (error && !(error.unsure && await checkSaved(key, menu))) {
                failed++;
                expired ||= !!error.expired;
                Object.assign(cell, { state: isDirty(cell) ? 'failed' : '', error: cell.unsure ? UNSURE : error.message });
            } else {
                // 보내는 동안 다시 고친 칸은 보낸 내용과 달라 저장 안 한 칸으로 남는다
                Object.assign(cell, { state: 'saved', saved: menu, unsure: false });
            }
            paint(key);
        }
    };
    await Promise.all([worker(), worker(), worker()]);

    saving = false;
    paintBar();
    const done = keys.length - failed;
    if (expired) say(SESSION_EXPIRED, true, true);
    else if (failed) say(`${done ? `${done}칸은 저장했고 ` : ''}${failed}칸은 저장하지 못했습니다.`, true);
    else say(`${done}칸을 저장했습니다.`);
    if (done) drawRecent();
}

/* ----- 이동 ----- */
function ask(title, text, choices) {
    const dialog = $('dialog');
    return new Promise(resolve => {
        $('dialog-title').textContent = title;
        $('dialog-text').textContent = text;
        $('dialog-acts').replaceChildren(...choices.map(([value, label, className = '']) =>
            button(`nav-btn ${className}`, label, () => dialog.close(value))));
        dialog.returnValue = '';
        dialog.addEventListener('close', () => resolve(dialog.returnValue), { once: true });
        dialog.showModal();
    });
}

async function canLeave(action) {
    if (saving || $('dialog').open) return false;
    flush();
    const keys = dirtyKeys();
    if (!keys.length) return true;
    const names = keys.slice(0, 4).map(nameOf).join('\n') + (keys.length > 4 ? `\n외 ${keys.length - 4}칸` : '');
    const answer = await ask(`저장하지 않은 칸이 ${keys.length}개 있습니다`, names,
        [['save', `저장하고 ${action}`, 'save-btn'], ['drop', `저장하지 않고 ${action}`], ['', '계속 편집']]);
    if (answer !== 'save') return answer === 'drop';
    await save();
    flush();
    return !dirtyKeys().length; // 실패했거나 저장하는 동안 다시 고친 칸이 있으면 이동하지 않는다
}

// 주를 새로 불러온다. addWeekend이면 지금 주의 입력을 그대로 두고 토·일만 더한다
async function load(date, addWeekend = false) {
    const id = ++loadId, previous = viewDate;
    closeEdit();
    viewDate = date;
    weekend ||= addWeekend || isWeekend(date);
    if (!addWeekend) cells.clear();
    loading = true;
    drawTitle();
    for (const box of [$('week-wrap'), $('day-list'), $('day-strip')]) {
        box.inert = true;
        box.setAttribute('aria-busy', 'true');
    }

    let menus = null;
    try {
        const saturday = addDays(mondayOf(date), 5);
        menus = await fetchMenus(weekend ? [saturday, addDays(saturday, 1)] : [date]);
    } catch (error) {
        console.error('Error fetching menus:', error);
    }
    if (id !== loadId) return false; // 그사이 다른 주로 옮겼으면 늦게 온 응답은 버린다

    loading = false;
    if (menus) {
        for (const key of order()) {
            const [day, type] = splitKey(key), saved = clean(menus[day][type]);
            if (!cells.has(key)) cells.set(key, { saved, draft: saved, state: '', error: '' });
        }
    } else if (addWeekend) {
        weekend = false;
        viewDate = previous;
        say('토·일 메뉴를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.', true);
    }
    loadFailed = !menus && !addWeekend;
    for (const box of [$('week-wrap'), $('day-list'), $('day-strip')]) {
        box.inert = false;
        box.removeAttribute('aria-busy');
    }
    draw();
    return !!menus;
}

async function goTo(date, key) {
    if (!date || saving) return;
    if (mondayOf(date) === mondayOf(viewDate) && cells.size && !loading) {
        if (isWeekend(date) && !weekend) {
            if (!await showWeekend(date)) return;
        } else {
            closeEdit();
            viewDate = date;
            draw();
        }
    } else {
        if (!await canLeave('이동')) {
            drawTitle(); // 달력에서 고른 날짜를 지금 날짜로 되돌린다
            return;
        }
        say('');
        if (!await load(date)) return;
    }
    if (key) openEdit(key);
}

async function showWeekend(date) {
    if (!cells.has(`${addDays(mondayOf(date), 5)}|breakfast`)) return load(date, true);
    closeEdit();
    weekend = true;
    viewDate = date;
    draw();
    return true;
}

function toggleWeekend() {
    if (saving || loading) return;
    if (loadFailed) {
        weekend = !weekend || isWeekend(viewDate);
        drawTitle();
        return;
    }
    if (!weekend) {
        showWeekend(viewDate);
        return;
    }
    closeEdit();
    if (dirtyKeys().some(key => isWeekend(splitKey(key)[0]))) {
        say('토·일에 저장하지 않은 칸이 있어 숨기지 않았습니다.', true);
        return;
    }
    weekend = false;
    if (isWeekend(viewDate)) viewDate = weekDays().at(-1);
    draw();
}

/* ----- 이벤트 ----- */
document.querySelectorAll('[data-move]').forEach(move => {
    move.addEventListener('click', () => goTo(addDays(mondayOf(viewDate), +move.dataset.move)));
});
document.querySelectorAll('.weekend').forEach(toggle => toggle.addEventListener('click', toggleWeekend));
document.querySelectorAll('.picker').forEach(picker => {
    // 날짜 제목 어디를 눌러도 달력 열기
    picker.addEventListener('click', () => {
        try {
            picker.showPicker();
        } catch (error) {
            // showPicker 미지원 브라우저는 기본 동작 사용
        }
    });
    // 연도를 키보드로 치는 동안의 0002년 같은 값으로는 이동하지 않는다
    picker.addEventListener('change', () => { if (picker.validity.valid) goTo(picker.value); });
    picker.addEventListener('blur', () => { picker.value = viewDate; });
});
$('reload').addEventListener('click', () => load(viewDate));
$('save').addEventListener('click', save);
$('next-empty').addEventListener('click', event => {
    event.stopPropagation();
    flush();
    const keys = order(), from = keys.indexOf(editKey || focusKey) + (editKey ? 1 : 0);
    const next = [...keys.slice(from), ...keys.slice(0, from)].find(key => cells.has(key) && !clean(cells.get(key).draft));
    if (next) openEdit(next);
});
$('revert-all').addEventListener('click', async () => {
    flush();
    const count = dirtyKeys().length;
    const answer = await ask(`${count}칸을 저장된 내용으로 되돌릴까요?`, '지금 입력한 내용은 사라집니다.',
        [['', '계속 편집'], ['revert', '되돌리기']]);
    if (answer !== 'revert') return;
    closeEdit();
    dirtyKeys().forEach(key => Object.assign(cells.get(key), { draft: cells.get(key).saved, state: '' }));
    say(dirtyKeys().length ? UNSURE : '', true);
    draw();
});
for (const [id, action] of [['view-link', '이동'], ['logout', '로그아웃']]) {
    $(id).addEventListener('click', async event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey) return; // 새 탭으로 열면 이 화면은 그대로 남는다
        event.preventDefault();
        if (saving) say('저장이 끝난 뒤 다시 눌러 주세요.');
        else if (await canLeave(action)) {
            leaving = true;
            location.href = $(id).href;
        }
    });
}

let pressedInCell = false;
document.addEventListener('pointerdown', event => { pressedInCell = !!event.target.closest('.cell'); });
document.addEventListener('click', event => {
    if (!event.target.isConnected || event.target.closest('dialog, [data-edit]')) return;
    const box = event.target.closest('.cell');
    if (!box) {
        if (!pressedInCell) closeEdit(); // 글자를 끌어서 고르다 칸 밖에서 놓은 것은 제외
    } else if (box.dataset.key !== editKey && !String(getSelection())) {
        openEdit(box.dataset.key);
    }
});

/*
 * 한글 조합 중에 누른 키는 브라우저에 따라 조합 중인 키와 조합이 끝난 키로 두 번 오거나 한 번만 온다.
 * Tab과 Esc는 조합이 끝난 뒤 한 번만 처리하고, 같은 키가 다시 오면 무시한다.
 */
let pendingKey = null; // 조합이 끝나기를 기다리는 키
let handledKey = null; // 이미 처리해 다시 오면 무시할 키

function editorKey(key, shift) {
    if (!editKey) return;
    if (key === 'Tab') {
        step(shift ? -1 : 1);
    } else {
        const closed = editKey;
        closeEdit();
        focusCell(closed);
    }
}

document.addEventListener('keydown', event => {
    const isSave = (event.metaKey || event.ctrlKey) && !event.altKey 
        && (event.key.toLowerCase() === 's' || (event.code === 'KeyS' && !/^[a-z]$/i.test(event.key))); // 한글 자판의 ㄴ도 포함
    const name = isSave ? 'save' : event.code || event.key;
    if (handledKey && handledKey.name === name && Date.now() - handledKey.time < 500) {
        event.preventDefault();
        return;
    }
    const composing = event.isComposing;
    if (isSave) {
        // 조합은 건드리지 않고 지금 보이는 글자를 저장한다
        event.preventDefault();
        if (composing) handledKey = { name, time: Date.now() };
        if (!event.repeat && !$('dialog').open) save();
        return;
    }
    if (event.target.matches('.cell textarea')) {
        const key = ['Tab', 'Escape'].find(value => value === event.key || value === event.code);
        pendingKey = null;
        if (!key || event.ctrlKey || event.metaKey || event.altKey) return;
        event.preventDefault();
        if (composing) pendingKey = { key, name, shift: event.shiftKey };
        else editorKey(key, event.shiftKey);
        return;
    }
    if (composing || event.ctrlKey || event.metaKey || event.altKey || !event.target.matches('td.cell')) return;
    const keys = order(), i = keys.indexOf(event.target.dataset.key), row = i % 3;
    const move = {
        ArrowUp: row ? i - 1 : -1, ArrowDown: row < 2 ? i + 1 : -1, ArrowLeft: i - 3, ArrowRight: i + 3,
        Home: row, End: keys.length - 3 + row,
    }[event.key];
    if (move !== undefined) {
        event.preventDefault();
        if (keys[move]) focusCell(keys[move]);
    } else if (event.key === 'Enter' || event.key === 'F2') {
        event.preventDefault();
        openEdit(keys[i]);
    }
});
document.addEventListener('keyup', event => {
    if (handledKey && (handledKey.name === event.code || (handledKey.name === 'save' && ['Meta', 'Control'].includes(event.key)))) handledKey = null;
});
document.addEventListener('compositionend', () => {
    // 마지막 글자가 입력칸에 들어간 다음에 처리한다
    setTimeout(() => {
        if (!pendingKey) return;
        const { key, name, shift } = pendingKey;
        pendingKey = null;
        handledKey = { name, time: Date.now() };
        editorKey(key, shift);
    });
});

addEventListener('beforeunload', event => {
    if (leaving) return;
    flush();
    if (saving || dirtyKeys().length) {
        event.preventDefault();
        event.returnValue = '';
    }
});
addEventListener('pageshow', () => { leaving = false; });
window.visualViewport?.addEventListener('resize', reveal);
wide.addEventListener('change', () => {
    const key = editKey;
    if (key) {
        // 이미 바뀐 화면 폭과 관계없이 입력한 글자를 먼저 담는다
        cells.get(key).draft = editor().value;
        editKey = null;
        viewDate = splitKey(key)[0];
    }
    if (loading) return;
    draw();
    if (key) openEdit(key);
});

/* ----- 시작 ----- */
if (/Mac/.test(navigator.platform)) $('save-key').textContent = '⌘S';
// 날짜나 끼니를 정한 링크로 들어오면 그 칸을 바로 연다
load(viewDate).then(loaded => {
    if (loaded && (config.date || config.type)) openEdit(`${viewDate}|${config.type || 'breakfast'}`);
});
drawRecent();
})();
