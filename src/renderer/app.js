// ContinuityDesk 메인 화면
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
let S = null;            // 최근 상태
let dragging = null;     // 화면 배치 드래그 중

const OS_NAME = { darwin: '맥', win32: '윈도우', linux: '리눅스' };
const OS_ICON = { darwin: '', win32: '⊞', linux: '🐧' };
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtSize = (n) => n > 1e9 ? (n / 1e9).toFixed(2) + ' GB' : n > 1e6 ? (n / 1e6).toFixed(1) + ' MB' : n > 1e3 ? (n / 1e3).toFixed(0) + ' KB' : n + ' B';

// ── 탭 ──
$$('.tab').forEach((b) => b.addEventListener('click', () => {
  $$('.tab').forEach((x) => x.classList.toggle('active', x === b));
  $$('.page').forEach((p) => p.classList.toggle('active', p.id === 'tab-' + b.dataset.tab));
  if (b.dataset.tab === 'layout') renderLayout();
}));

// ── 상태 반영 ──
function render() {
  if (!S) return;
  renderMe();
  renderDevices();
  if ($('#tab-layout').classList.contains('active') && !dragging) renderLayout();
  renderFeatures();
  renderTransfers();
  renderPerms();
  renderStatus();
}

function renderMe() {
  if (!$('#meName').querySelector('input')) $('#meName').textContent = S.me.name;
  $('#mePin').textContent = S.me.pin.replace(/(\d{3})(\d{3})/, '$1 $2');
  $('#meAddr').textContent = `${OS_NAME[S.me.os] || S.me.os} · ${S.me.ips.join(', ') || '네트워크 없음'} · 화면 ${S.me.info.displays.length}개`;
}

function deviceDisplaysHtml(d) {
  if (!d.info) return '';
  const opts = d.info.displays.map((x, i) =>
    `<option value="${x.id}">${esc(x.label || '화면 ' + (i + 1))} (${x.px.w}×${x.px.h})${x.primary ? ' · 주화면' : ''}</option>`).join('');
  return d.info.displays.length > 1 ? `<select class="disp" data-id="${d.id}">${opts}</select>` : '';
}

function renderDevices() {
  const list = $('#deviceList');
  if (!S.devices.length) {
    list.innerHTML = `<div class="empty">아직 찾은 컴퓨터가 없습니다.<br>다른 컴퓨터에서도 ContinuityDesk를 실행하세요. 안 보이면 위에 IP 주소를 넣어 연결하세요.</div>`;
    return;
  }
  // 선택 상태 보존
  const sel = {};
  $$('select.disp').forEach((s) => (sel[s.dataset.id] = s.value));
  list.innerHTML = S.devices.map((d) => {
    const st = d.connected ? '<span class="dot on"></span>연결됨' : d.online ? '<span class="dot"></span>연결 안 됨' : '<span class="dot off"></span>꺼져 있음';
    const ctl = S.uc.target === d.id ? '<span class="badge">지금 조작 중</span>' : S.uc.remote === d.id ? '<span class="badge">이 컴퓨터를 조작 중</span>' : '';
    const btns = d.connected ? `
        <button data-act="view" data-id="${d.id}">화면 보기</button>
        <button data-act="virtual" data-id="${d.id}">확장 모니터로 쓰기</button>
        <button data-act="files" data-id="${d.id}" class="secondary">파일 보내기</button>
        <button data-act="disconnect" data-id="${d.id}" class="ghost">끊기</button>`
      : d.online ? `<button data-act="connect" data-id="${d.id}">연결</button>` : '';
    const forget = d.trusted ? `<button data-act="forget" data-id="${d.id}" class="ghost small">기기 삭제</button>` : '';
    const info = d.info ? `${d.info.displays.map((x) => `${x.px.w}×${x.px.h}`).join(' + ')}` : (d.addresses || []).join(', ');
    return `<div class="card device ${d.connected ? 'connected' : ''}" data-id="${d.id}">
      <div class="dev-icon">${OS_ICON[d.os] || '🖥️'}</div>
      <div class="dev-body">
        <div class="dev-name">${esc(d.name)} ${ctl}</div>
        <div class="muted">${OS_NAME[d.os] || ''} · ${st} · ${esc(info)}</div>
        <div class="dev-actions">${deviceDisplaysHtml(d)}${btns}${forget}</div>
      </div>
    </div>`;
  }).join('');
  $$('select.disp').forEach((s) => { if (sel[s.dataset.id]) s.value = sel[s.dataset.id]; });
}

$('#deviceList').addEventListener('click', async (e) => {
  const b = e.target.closest('button[data-act]');
  if (!b) return;
  const id = b.dataset.id;
  const act = b.dataset.act;
  if (act === 'connect') {
    b.disabled = true; b.textContent = '연결 중…';
    const r = await dl.invoke('connect', id);
    if (!r.ok) { alertBox('연결하지 못했습니다: ' + r.error); }
  } else if (act === 'view') {
    const sel = document.querySelector(`select.disp[data-id="${id}"]`);
    dl.invoke('view', id, 'mirror', sel ? sel.value : undefined);
  } else if (act === 'virtual') dl.invoke('view', id, 'virtual');
  else if (act === 'files') dl.invoke('send-files', id, []);
  else if (act === 'disconnect') dl.invoke('disconnect', id);
  else if (act === 'forget') { if (confirm('이 기기를 삭제할까요? 다음에 연결할 때 PIN을 다시 입력해야 합니다.')) dl.invoke('forget', id); }
});

// 파일 끌어다 놓기 → 기기로 전송
$('#deviceList').addEventListener('dragover', (e) => {
  const card = e.target.closest('.device.connected');
  if (card) { e.preventDefault(); card.classList.add('drop'); }
});
$('#deviceList').addEventListener('dragleave', (e) => {
  const card = e.target.closest('.device');
  if (card) card.classList.remove('drop');
});
$('#deviceList').addEventListener('drop', (e) => {
  const card = e.target.closest('.device.connected');
  if (!card) return;
  e.preventDefault();
  card.classList.remove('drop');
  const paths = [...e.dataTransfer.files].map((f) => dl.filePath(f)).filter(Boolean);
  if (paths.length) dl.invoke('send-files', card.dataset.id, paths);
});
document.addEventListener('dragover', (e) => e.preventDefault());
document.addEventListener('drop', (e) => e.preventDefault());

$('#manualForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const v = $('#manualAddr').value.trim();
  if (!v) return;
  const r = await dl.invoke('connect', v);
  if (!r.ok) alertBox('연결하지 못했습니다: ' + r.error + '\n상대 컴퓨터에서 ContinuityDesk가 켜져 있는지, 같은 공유기인지 확인하세요.');
  else $('#manualAddr').value = '';
});

$('#renameBtn').addEventListener('click', () => {
  const box = $('#meName');
  if (box.querySelector('input')) return;
  const inp = document.createElement('input');
  inp.value = S.me.name; inp.className = 'rename';
  box.textContent = ''; box.appendChild(inp); inp.focus(); inp.select();
  const done = () => { dl.invoke('set-name', inp.value.trim()); box.textContent = inp.value.trim() || S.me.name; };
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') inp.blur(); if (e.key === 'Escape') { inp.value = S.me.name; inp.blur(); } });
  inp.addEventListener('blur', done);
});
$('#newPinBtn').addEventListener('click', () => dl.invoke('new-pin'));

// ── 화면 배치 ──
function layoutDevices() {
  const out = [{ id: S.me.id, name: S.me.name + ' (이 컴퓨터)', os: S.me.os, info: S.me.info, me: true }];
  for (const d of S.devices) if (d.connected && d.info) out.push(d);
  return out.filter((d) => S.layout[d.id]);
}

let L = {};      // 편집 중인 레이아웃
let view = { scale: 0.1, ox: 0, oy: 0 };

function renderLayout() {
  if (!S) return;
  const area = $('#layoutArea');
  const devs = layoutDevices();
  if (!dragging) L = JSON.parse(JSON.stringify(S.layout));
  if (devs.length < 2) {
    area.innerHTML = `<div class="empty">다른 컴퓨터를 연결하면 여기서 화면 위치를 정할 수 있습니다.</div>`;
    area.querySelectorAll('.screen').forEach((n) => n.remove());
  }
  // 보기 범위 계산
  let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
  for (const d of devs) { const r = L[d.id]; x1 = Math.min(x1, r.x); y1 = Math.min(y1, r.y); x2 = Math.max(x2, r.x + r.w); y2 = Math.max(y2, r.y + r.h); }
  const W = area.clientWidth, H = area.clientHeight;
  const pad = 60;
  const bw = (x2 - x1) || 1, bh = (y2 - y1) || 1;
  view.scale = Math.min((W - pad * 2) / (bw * 1.6), (H - pad * 2) / (bh * 1.6), 0.25);
  view.ox = W / 2 - (x1 + bw / 2) * view.scale;
  view.oy = H / 2 - (y1 + bh / 2) * view.scale;
  if (devs.length < 2) return;
  area.innerHTML = devs.map((d) => {
    const r = L[d.id];
    const inner = d.info.displays.map((x) => {
      const bb = d.info.bbox;
      return `<div class="mon" style="left:${(x.bounds.x - bb.x) / bb.width * 100}%;top:${(x.bounds.y - bb.y) / bb.height * 100}%;width:${x.bounds.width / bb.width * 100}%;height:${x.bounds.height / bb.height * 100}%"></div>`;
    }).join('');
    const active = S.uc.target === d.id || (d.me && !S.uc.active && !S.uc.remote);
    return `<div class="screen ${d.me ? 'me' : ''} ${active ? 'cursor' : ''}" data-id="${d.id}"
      style="left:${view.ox + r.x * view.scale}px;top:${view.oy + r.y * view.scale}px;width:${r.w * view.scale}px;height:${r.h * view.scale}px">
      ${inner}<div class="screen-label"><b>${OS_ICON[d.os] || ''} ${esc(d.name)}</b><span>${d.info.displays.map((x) => `${x.px.w}×${x.px.h}`).join(' + ')}</span></div></div>`;
  }).join('');
}

$('#layoutArea').addEventListener('pointerdown', (e) => {
  const el = e.target.closest('.screen');
  if (!el) return;
  el.setPointerCapture(e.pointerId);
  const id = el.dataset.id;
  dragging = { id, el, sx: e.clientX, sy: e.clientY, ox: L[id].x, oy: L[id].y };
  el.classList.add('dragging');
});
$('#layoutArea').addEventListener('pointermove', (e) => {
  if (!dragging) return;
  const r = L[dragging.id];
  r.x = dragging.ox + (e.clientX - dragging.sx) / view.scale;
  r.y = dragging.oy + (e.clientY - dragging.sy) / view.scale;
  dragging.el.style.left = view.ox + r.x * view.scale + 'px';
  dragging.el.style.top = view.oy + r.y * view.scale + 'px';
});
$('#layoutArea').addEventListener('pointerup', () => {
  if (!dragging) return;
  snap(dragging.id);
  dragging.el.classList.remove('dragging');
  dragging = null;
  const ids = layoutDevices().map((d) => d.id);
  const out = {};
  for (const id of ids) out[id] = L[id];
  dl.invoke('set-layout', out);
  renderLayout();
});

// 다른 화면의 가장자리에 딱 붙게 (유니버설 컨트롤처럼)
function snap(id) {
  const R = L[id];
  const others = layoutDevices().map((d) => d.id).filter((x) => x !== id).map((x) => L[x]);
  const minOverlap = (a, b) => Math.min(a, b) * 0.2;
  let best = null;
  for (const O of others) {
    const cy = Math.min(Math.max(R.y, O.y - R.h + minOverlap(R.h, O.h)), O.y + O.h - minOverlap(R.h, O.h));
    const cx = Math.min(Math.max(R.x, O.x - R.w + minOverlap(R.w, O.w)), O.x + O.w - minOverlap(R.w, O.w));
    const cands = [
      { x: O.x + O.w, y: cy }, { x: O.x - R.w, y: cy },
      { x: cx, y: O.y + O.h }, { x: cx, y: O.y - R.h }
    ];
    for (const c of cands) {
      // 가장자리 정렬 보정 (위/아래 끝 맞춤)
      if (Math.abs(c.y - O.y) < R.h * 0.08) c.y = O.y;
      if (Math.abs(c.y + R.h - (O.y + O.h)) < R.h * 0.08) c.y = O.y + O.h - R.h;
      if (Math.abs(c.x - O.x) < R.w * 0.08) c.x = O.x;
      const overlapsAny = others.some((P) => c.x < P.x + P.w - 1 && c.x + R.w > P.x + 1 && c.y < P.y + P.h - 1 && c.y + R.h > P.y + 1);
      if (overlapsAny) continue;
      const dist = Math.hypot(c.x - R.x, c.y - R.y);
      if (!best || dist < best.dist) best = { ...c, dist };
    }
  }
  if (best) { R.x = Math.round(best.x); R.y = Math.round(best.y); }
}

$('#layoutReset').addEventListener('click', () => dl.invoke('reset-layout'));
window.addEventListener('resize', () => { if ($('#tab-layout').classList.contains('active')) renderLayout(); });

// ── 기능·화질 ──
function renderFeatures() {
  $$('[data-f]').forEach((el) => {
    if (document.activeElement === el) return;
    const v = S.features[el.dataset.f];
    if (el.type === 'checkbox') el.checked = !!v; else el.value = String(v);
  });
  $$('[data-q]').forEach((el) => {
    if (document.activeElement === el) return;
    const v = S.quality[el.dataset.q];
    if (el.type === 'checkbox') el.checked = !!v; else el.value = String(v);
  });
  $('#bitrateVal').textContent = `${S.quality.bitrate} Mbps`;
}
$$('[data-f]').forEach((el) => el.addEventListener('change', () => {
  const v = el.type === 'checkbox' ? el.checked : Number(el.value);
  dl.invoke('set-features', { [el.dataset.f]: v });
}));
$$('[data-q]').forEach((el) => el.addEventListener(el.type === 'range' ? 'input' : 'change', () => {
  let v = el.type === 'checkbox' ? el.checked : el.value;
  if (['fps', 'bitrate'].includes(el.dataset.q)) v = Number(v);
  if (el.dataset.q === 'bitrate') $('#bitrateVal').textContent = `${v} Mbps`;
  dl.invoke('set-quality', { [el.dataset.q]: v });
}));
$('#vddBtn').addEventListener('click', () => dl.invoke('open-url', 'https://github.com/VirtualDrivers/Virtual-Display-Driver/releases'));

// ── 파일 ──
function renderTransfers() {
  $('#recvDir').textContent = S.receiveDir;
  const list = $('#transferList');
  if (!S.transfers.length) { list.innerHTML = '<div class="empty">아직 주고받은 파일이 없습니다. 기기 카드로 파일을 끌어다 놓아 보세요.</div>'; return; }
  list.innerHTML = S.transfers.slice().reverse().map((t) => {
    const pct = t.size ? Math.min(100, (t.done / t.size) * 100) : 100;
    return `<div class="card transfer">
      <div class="t-head"><span>${t.dir === 'in' ? '⬇️' : '⬆️'} ${esc(t.name)}</span><span class="muted">${t.dir === 'in' ? '보낸 기기' : '받는 기기'}: ${esc(t.peerName)}</span></div>
      <div class="bar"><div style="width:${pct}%"></div></div>
      <div class="t-foot muted"><span>${fmtSize(t.done)} / ${fmtSize(t.size)} · ${esc(t.state)}</span>
      ${t.dir === 'in' && t.state === '완료' ? `<button class="link" data-show="${esc(t.path)}">폴더에서 보기</button>` : ''}</div>
    </div>`;
  }).join('');
}
$('#transferList').addEventListener('click', (e) => { const b = e.target.closest('[data-show]'); if (b) dl.invoke('show-item', b.dataset.show); });
$('#recvDir').addEventListener('click', (e) => { e.preventDefault(); dl.invoke('open-path', S.receiveDir); });

// ── 권한 ──
function renderPerms() {
  const rows = [];
  const ok = (b) => b ? '<span class="ok">✔ 허용됨</span>' : '<span class="bad">✖ 필요</span>';
  rows.push(`<div class="field"><div><b>입력 도우미</b><div class="muted">${S.helper.available ? '실행 중' : esc(S.helper.error || '실행 안 됨')}</div></div>${ok(S.helper.available)}</div>`);
  if (S.me.os === 'darwin') {
    rows.push(`<div class="field"><div><b>화면 기록</b><div class="muted">내 화면을 다른 컴퓨터로 보낼 때 필요</div></div>
      <div>${ok(S.perms.screen === 'granted')} <button class="secondary small" data-url="x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture">설정 열기</button></div></div>`);
    rows.push(`<div class="field"><div><b>손쉬운 사용</b><div class="muted">다른 컴퓨터에서 이 맥을 조작하거나, 이 맥 키보드·마우스로 넘어갈 때 필요</div></div>
      <div>${ok(S.perms.accessibility)} <button class="secondary small" data-url="x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility">설정 열기</button></div></div>`);
    rows.push(`<div class="field"><div><b>입력 모니터링</b><div class="muted">유니버설 컨트롤로 키보드를 넘길 때 필요할 수 있음</div></div>
      <div><button class="secondary small" data-url="x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent">설정 열기</button></div></div>`);
    rows.push(`<div class="field"><div class="muted">권한을 켠 뒤에는 ContinuityDesk를 완전히 종료(⌘Q)했다가 다시 실행하세요.</div><button id="reqAccess" class="small">권한 요청하기</button></div>`);
  }
  $('#permList').innerHTML = rows.join('');
  const rq = $('#reqAccess'); if (rq) rq.onclick = () => dl.invoke('request-access');
}
$('#permList').addEventListener('click', (e) => { const b = e.target.closest('[data-url]'); if (b) dl.invoke('open-url', b.dataset.url); });

function renderStatus() {
  const el = $('#ucStatus');
  const name = (id) => (S.devices.find((d) => d.id === id) || {}).name || '';
  const n = S.devices.filter((d) => d.connected).length;
  if (S.uc.active) el.innerHTML = `<b>🖱️ ${esc(name(S.uc.target))}</b> 조작 중<br><span class="muted">되돌리기: Ctrl+Alt+K</span>`;
  else if (S.uc.remote) el.innerHTML = `<b>${esc(name(S.uc.remote))}</b>에서<br>이 컴퓨터를 조작 중`;
  else el.innerHTML = `연결된 기기 <b>${n}</b>대` + (S.hosting.length ? `<br>화면 보내는 중 ${S.hosting.length}` : '');
  const warn = !S.helper.available || (S.me.os === 'darwin' && (!S.perms.accessibility || S.perms.screen !== 'granted'));
  document.querySelector('[data-tab="about"]').classList.toggle('warn', warn);
}

// ── PIN ──
let pinKey = null;
dl.on('pin-required', (req) => {
  pinKey = req.key;
  $('#pinText').innerHTML = req.wrong
    ? `PIN이 틀렸습니다. <b>${esc(req.name)}</b> 화면의 PIN을 다시 입력하세요. (남은 기회 ${req.left}번)`
    : `<b>${esc(req.name)}</b>(${esc(req.addr)})의 ContinuityDesk 기기 화면에 보이는 PIN 6자리를 입력하세요.`;
  $('#pinInput').value = '';
  $('#pinModal').hidden = false;
  setTimeout(() => $('#pinInput').focus(), 50);
});
function closePin() { $('#pinModal').hidden = true; pinKey = null; }
$('#pinOk').addEventListener('click', () => { if (pinKey) dl.invoke('submit-pin', pinKey, $('#pinInput').value.replace(/\s/g, '')); closePin(); });
$('#pinCancel').addEventListener('click', () => { if (pinKey) dl.invoke('cancel-pin', pinKey); closePin(); });
$('#pinInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#pinOk').click(); });

function alertBox(msg) { alert(msg); }

// ── 시작 ──
dl.on('state', (s) => { S = s; render(); });
dl.invoke('get-state').then((s) => { S = s; render(); });
