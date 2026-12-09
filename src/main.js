// ContinuityDesk — 메인 프로세스
const {
  app, BrowserWindow, ipcMain, screen, desktopCapturer, clipboard, shell,
  systemPreferences, dialog, globalShortcut, Notification, Tray, Menu, nativeImage, powerMonitor
} = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const crypto = require('crypto');
const { Config } = require('./config');
const { Network, localIPv4 } = require('./network');
const { Helper } = require('./helper');
const { mapKey } = require('./keymap');

if (!app.requestSingleInstanceLock()) { app.quit(); process.exit(0); }

// 화면 캡처·코덱 관련 크롬 기능
app.commandLine.appendSwitch('enable-features', 'PlatformHEVCEncoderSupport,WebRtcAllowH265Send,WebRtcAllowH265Receive');
app.commandLine.appendSwitch('force-fieldtrials', 'WebRTC-Video-H26xPacketBuffer/Enabled/');
app.commandLine.appendSwitch('disable-renderer-backgrounding');
app.commandLine.appendSwitch('disable-background-timer-throttling');

let config, net, helper;
let mainWin = null;
let tray = null;
const RES = path.join(__dirname, '..', 'assets');

// ───────────────────────── 화면 정보 ─────────────────────────
function myDisplays() {
  return screen.getAllDisplays().map((d) => ({
    id: d.id,
    label: d.label || '',
    bounds: d.bounds,
    scale: d.scaleFactor,
    px: { w: Math.round(d.bounds.width * d.scaleFactor), h: Math.round(d.bounds.height * d.scaleFactor) },
    primary: d.id === screen.getPrimaryDisplay().id,
    internal: !!d.internal
  }));
}

function bboxOf(displays) {
  let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
  for (const d of displays) {
    const b = d.bounds;
    x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y);
    x2 = Math.max(x2, b.x + b.width); y2 = Math.max(y2, b.y + b.height);
  }
  if (!isFinite(x1)) return { x: 0, y: 0, width: 1920, height: 1080 };
  return { x: x1, y: y1, width: x2 - x1, height: y2 - y1 };
}

function myInfo() {
  const displays = myDisplays();
  return { t: 'info', displays, bbox: bboxOf(displays), os: process.platform, name: config.data.name };
}

function infoOf(id) {
  if (id === config.data.id) return myInfo();
  const p = net.peers.get(id);
  return p && p.info;
}

// ───────────────────────── 화면 배치(레이아웃) ─────────────────────────
function knownDeviceIds() {
  const ids = new Set([config.data.id]);
  for (const p of net.peers.values()) if (p.info) ids.add(p.id);
  return [...ids];
}

function ensureLayout() {
  const L = config.data.layout;
  let changed = false;
  const ids = knownDeviceIds().sort();
  for (const id of ids) {
    const info = infoOf(id);
    if (!info) continue;
    const w = info.bbox.width, h = info.bbox.height;
    if (!L[id]) {
      // 정해진 순서(id순)로 오른쪽에 붙임 → 양쪽 컴퓨터에서 같은 결과
      let right = -Infinity;
      for (const other of ids) if (other !== id && L[other]) right = Math.max(right, L[other].x + L[other].w);
      L[id] = { x: isFinite(right) ? right : 0, y: 0, w, h };
      changed = true;
    } else if (L[id].w !== w || L[id].h !== h) {
      L[id].w = w; L[id].h = h; changed = true;
    }
  }
  if (changed) config.save();
}

function toLayout(id, p) {
  const r = config.data.layout[id];
  const info = infoOf(id);
  if (!r || !info) return null;
  return { x: r.x + (p.x - info.bbox.x), y: r.y + (p.y - info.bbox.y) };
}

function layoutToLocal(id, lp) {
  const r = config.data.layout[id];
  const info = infoOf(id);
  if (!r || !info) return null;
  const bb = info.bbox;
  let x = bb.x + Math.min(Math.max(lp.x - r.x, 0), bb.width - 1);
  let y = bb.y + Math.min(Math.max(lp.y - r.y, 0), bb.height - 1);
  return clampToDisplays(info.displays, x, y);
}

function clampToDisplays(displays, x, y) {
  let best = null, bestD = Infinity;
  for (const d of displays) {
    const b = d.bounds;
    const cx = Math.min(Math.max(x, b.x), b.x + b.width - 1);
    const cy = Math.min(Math.max(y, b.y), b.y + b.height - 1);
    const dist = (cx - x) ** 2 + (cy - y) ** 2;
    if (dist < bestD) { bestD = dist; best = { x: cx, y: cy }; }
  }
  return best || { x, y };
}

function displayAt(displays, x, y) {
  return displays.find((d) => x >= d.bounds.x && x < d.bounds.x + d.bounds.width && y >= d.bounds.y && y < d.bounds.y + d.bounds.height);
}

// 레이아웃 좌표 lp에 있는 기기 (exclude 제외, 연결된 기기와 나만)
function deviceAt(lp, exclude) {
  if (!lp) return null;
  const tol = 6;
  for (const id of knownDeviceIds()) {
    if (id === exclude) continue;
    if (id !== config.data.id && !net.peers.has(id)) continue;
    const r = config.data.layout[id];
    if (!r) continue;
    if (lp.x >= r.x - tol && lp.x <= r.x + r.w + tol && lp.y >= r.y - tol && lp.y <= r.y + r.h + tol) return id;
  }
  return null;
}

function setLayout(layout, ts, fromPeer) {
  config.data.layout = { ...config.data.layout, ...layout };
  config.data.layoutTs = ts;
  config.save();
  if (!fromPeer) net.broadcast({ t: 'layout', layout: config.data.layout, ts });
  pushState();
}

// ───────────────────────── 유니버설 컨트롤 ─────────────────────────
// 내가 조작하는 쪽(controller)
const uc = { active: false, target: null, entry: null, cooldownUntil: 0, edgeSince: 0 };
// 남이 나를 조작하는 중(remote)
let ucRemote = null; // {controller, x, y}

function ucPoll() {
  const f = config.data.features;
  if (!f.universalControl || uc.active || ucRemote || !helper.available || net.peers.size === 0) return;
  const now = Date.now();
  if (now < uc.cooldownUntil) return;
  const p = screen.getCursorScreenPoint();
  const displays = myDisplays();
  const bb = bboxOf(displays);
  let off = null;
  if (p.x <= bb.x) off = [-4, 0];
  else if (p.x >= bb.x + bb.width - 1) off = [4, 0];
  else if (p.y <= bb.y) off = [0, -4];
  else if (p.y >= bb.y + bb.height - 1) off = [0, 4];
  if (!off) { uc.edgeSince = 0; return; }
  const lp = toLayout(config.data.id, { x: p.x + off[0], y: p.y + off[1] });
  const target = deviceAt(lp, config.data.id);
  if (!target) { uc.edgeSince = 0; return; }
  if (f.edgeDelay > 0) {
    if (!uc.edgeSince) { uc.edgeSince = now; return; }
    if (now - uc.edgeSince < f.edgeDelay) return;
  }
  uc.edgeSince = 0;
  ucEnter(target, lp);
}

function ucEnter(targetId, lp) {
  const peer = net.peers.get(targetId);
  const pt = layoutToLocal(targetId, lp);
  if (!peer || !pt) return;
  if (!uc.active) {
    uc.entry = screen.getCursorScreenPoint();
    helper.grabStart();
  }
  uc.active = true;
  uc.target = targetId;
  peer.send({ t: 'uc_enter', x: pt.x, y: pt.y });
  pushState();
}

function inwardPoint(x, y) {
  const displays = myDisplays();
  const c = clampToDisplays(displays, x, y);
  const d = displayAt(displays, c.x, c.y) || displays[0];
  const b = d.bounds;
  return {
    x: Math.min(Math.max(c.x, b.x + 6), b.x + b.width - 7),
    y: Math.min(Math.max(c.y, b.y + 6), b.y + b.height - 7)
  };
}

function ucReturn(lp) {
  if (!uc.active) return;
  helper.grabStop();
  const prev = uc.target && net.peers.get(uc.target);
  if (prev) prev.send({ t: 'uc_leave' });
  uc.active = false;
  uc.target = null;
  let pt = lp ? layoutToLocal(config.data.id, lp) : uc.entry;
  if (pt) { pt = inwardPoint(pt.x, pt.y); helper.warp(pt.x, pt.y); }
  uc.cooldownUntil = Date.now() + 400;
  pushState();
}

function onHelperEvent(ev) {
  if (ev.ev === 'escape') { ucReturn(null); return; }
  if (!uc.active) return;
  const peer = net.peers.get(uc.target);
  if (!peer) { ucReturn(null); return; }
  if (ev.ev === 'key') {
    const code = mapKey(ev.code, process.platform, peer.os, config.data.features);
    if (code) peer.send({ t: 'uc_in', e: { k: 'key', code, down: ev.down } });
  } else if (ev.ev === 'rel') {
    // 윈도우 도우미는 실제 픽셀 단위 → 포인트로 환산 (고해상도 화면에서 너무 빨라지지 않게)
    let dx = ev.dx, dy = ev.dy;
    if (process.platform === 'win32' && uc.entry) {
      const s = screen.getDisplayNearestPoint(uc.entry).scaleFactor || 1;
      uc.fx = (uc.fx || 0) + dx / s; uc.fy = (uc.fy || 0) + dy / s;
      dx = Math.trunc(uc.fx); dy = Math.trunc(uc.fy);
      uc.fx -= dx; uc.fy -= dy;
      if (!dx && !dy) return;
    }
    peer.send({ t: 'uc_in', e: { k: 'rel', dx, dy } });
  } else if (ev.ev === 'btn') {
    peer.send({ t: 'uc_in', e: { k: 'btn', b: ev.b, down: ev.down } });
  } else if (ev.ev === 'wheel') {
    peer.send({ t: 'uc_in', e: { k: 'wheel', dx: ev.dx, dy: ev.dy } });
  }
}

function onUcEdge(peer, msg) {
  if (!uc.active || uc.target !== peer.id) return;
  const lp = { x: msg.lx, y: msg.ly };
  const dest = deviceAt(lp, peer.id);
  if (dest === config.data.id || !dest) return ucReturn(dest ? lp : null);
  ucEnter(dest, lp); // 다른 컴퓨터로 바로 이어서 넘어감
}

function onUcIn(peer, e) {
  if (!ucRemote || ucRemote.controller !== peer.id) return;
  if (e.k === 'rel') {
    const info = myInfo();
    const nx = ucRemote.x + e.dx, ny = ucRemote.y + e.dy;
    if (displayAt(info.displays, nx, ny)) {
      ucRemote.x = nx; ucRemote.y = ny;
    } else {
      const bb = info.bbox;
      const outside = nx < bb.x || ny < bb.y || nx >= bb.x + bb.width || ny >= bb.y + bb.height;
      if (outside) {
        const lp = toLayout(config.data.id, { x: nx, y: ny });
        if (deviceAt(lp, config.data.id)) {
          helper.releaseAll();
          peer.send({ t: 'uc_edge', lx: lp.x, ly: lp.y });
          ucRemote = null;
          pushState();
          return;
        }
      }
      const c = clampToDisplays(info.displays, nx, ny);
      ucRemote.x = c.x; ucRemote.y = c.y;
    }
    helper.move(ucRemote.x, ucRemote.y);
  } else if (e.k === 'btn') helper.button(e.b, e.down);
  else if (e.k === 'wheel') helper.wheel(e.dx, e.dy);
  else if (e.k === 'key') helper.key(e.code, e.down);
}

// ───────────────────────── 화면 스트리밍 ─────────────────────────
const viewerSessions = new Map(); // sid -> {peerId, win, mode}
const hostSessions = new Map();   // sid -> {peerId, win, displayId, bounds, vdId, sourceId, quality}

function openViewer(peerId, mode, displayId) {
  const peer = net.peers.get(peerId);
  if (!peer) return;
  const sid = crypto.randomBytes(8).toString('hex');
  const pd = screen.getPrimaryDisplay();
  const win = new BrowserWindow({
    width: 1280, height: 800, backgroundColor: '#000', title: `${peer.name} — ContinuityDesk`,
    autoHideMenuBar: true, fullscreen: mode === 'virtual',
    webPreferences: { preload: path.join(__dirname, 'preload.js'), backgroundThrottling: false }
  });
  win.loadFile(path.join(__dirname, 'renderer', 'viewer.html'), { query: { sid } });
  const viewer = { w: Math.round(pd.size.width * pd.scaleFactor), h: Math.round(pd.size.height * pd.scaleFactor), scale: pd.scaleFactor };
  viewerSessions.set(sid, { peerId, win, mode, displayId, viewer });
  win.on('closed', () => {
    viewerSessions.delete(sid);
    const p = net.peers.get(peerId);
    if (p) p.send({ t: 'stream_stop', sid });
  });
  peer.send({ t: 'stream_request', sid, mode, displayId, quality: config.data.quality, viewer });
}

function retryViewer(sid, override) {
  const v = viewerSessions.get(sid);
  const p = v && net.peers.get(v.peerId);
  if (!p) return;
  p.send({ t: 'stream_stop', sid });
  p.send({ t: 'stream_request', sid, mode: v.mode, displayId: v.displayId, quality: { ...config.data.quality, ...override }, viewer: v.viewer });
}

function waitForDisplay(id, ms) {
  return new Promise((resolve) => {
    const start = Date.now();
    const tick = () => {
      const d = screen.getAllDisplays().find((x) => String(x.id) === String(id));
      if (d) return resolve(d);
      if (Date.now() - start > ms) return resolve(null);
      setTimeout(tick, 150);
    };
    tick();
  });
}

const RES_PRESET = { '1080p': [1920, 1080], '1440p': [2560, 1440], '4k': [3840, 2160] };

async function onStreamRequest(peer, msg) {
  const { sid, mode, quality = config.data.quality } = msg;
  let display = null;
  let vdId = null;
  try {
    if (mode === 'virtual') {
      if (process.platform === 'darwin') {
        // 상대 화면 비율에 맞춘 가상 모니터 생성 (HiDPI)
        let [mw, mh] = RES_PRESET[quality.resolution] || [msg.viewer.w, msg.viewer.h];
        const vw = msg.viewer.w, vh = msg.viewer.h;
        const s = Math.min(1, mw / vw, mh / vh);
        const w = Math.round((vw * s) / 2) * 2, h = Math.round((vh * s) / 2) * 2;
        const r = await helper.createVirtualDisplay({
          w, h, hz: quality.fps > 60 ? 120 : 60, hidpi: true, name: `ContinuityDesk ${peer.name}`.slice(0, 30)
        });
        if (!r.ok) throw new Error('가상 모니터를 만들지 못했습니다: ' + (r.error || ''));
        vdId = r.displayId;
        display = await waitForDisplay(vdId, 4000);
        if (!display) throw new Error('가상 모니터가 나타나지 않았습니다.');
      } else {
        display = screen.getAllDisplays().find((d) => /virtual|vdd|idd|mtt/i.test(d.label || ''));
        if (!display) {
          peer.send({ t: 'stream_error', sid, code: 'win_vd_missing',
            message: '윈도우에 가상 디스플레이 드라이버가 없습니다. 윈도우 쪽 ContinuityDesk의 [기능] 탭에서 설치 안내를 확인하세요.' });
          return;
        }
      }
    } else {
      display = screen.getAllDisplays().find((d) => String(d.id) === String(msg.displayId)) || screen.getPrimaryDisplay();
    }
    const sources = await desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } });
    const src = sources.find((s) => String(s.display_id) === String(display.id)) || sources[0];
    if (!src) throw new Error('캡처할 화면을 찾지 못했습니다. 화면 기록 권한을 확인하세요.');

    const win = new BrowserWindow({
      show: false, width: 320, height: 240,
      webPreferences: { preload: path.join(__dirname, 'preload.js'), backgroundThrottling: false }
    });
    const pxW = Math.round(display.bounds.width * display.scaleFactor);
    const pxH = Math.round(display.bounds.height * display.scaleFactor);
    hostSessions.set(sid, {
      peerId: peer.id, win, displayId: display.id, bounds: display.bounds, vdId,
      sourceId: src.id, quality, px: { w: pxW, h: pxH }
    });
    win.loadFile(path.join(__dirname, 'renderer', 'capture.html'), { query: { sid } });
    win.on('closed', () => { const cur = hostSessions.get(sid); if (cur && cur.win === win) stopHostSession(sid, false); });
    peer.send({ t: 'stream_info', sid, name: display.label || `화면 ${display.id}`, w: pxW, h: pxH, virtual: !!vdId });
    pushState();
  } catch (e) {
    if (vdId) helper.destroyVirtualDisplay(vdId);
    peer.send({ t: 'stream_error', sid, message: String(e.message || e) });
  }
}

function stopHostSession(sid, closeWin = true) {
  const s = hostSessions.get(sid);
  if (!s) return;
  hostSessions.delete(sid);
  if (closeWin && !s.win.isDestroyed()) s.win.close();
  if (s.vdId) helper.destroyVirtualDisplay(s.vdId);
  pushState();
}

function onRemoteDesktopInput(peer, msg) {
  const s = hostSessions.get(msg.sid);
  if (!s || s.peerId !== peer.id) return;
  const e = msg.e;
  if (e.k === 'abs') {
    const b = s.bounds;
    helper.move(b.x + e.nx * b.width, b.y + e.ny * b.height);
  } else if (e.k === 'btn') helper.button(e.b, e.down);
  else if (e.k === 'wheel') helper.wheel(e.dx, e.dy);
  else if (e.k === 'key') {
    const code = mapKey(e.code, peer.os, process.platform, config.data.features);
    if (code) helper.key(code, e.down);
  }
}

// ───────────────────────── 파일 전송 ─────────────────────────
const transfers = new Map(); // fid -> {dir:'out'|'in', name, size, done, peerName, stream, path, state}
const FILE_FRAME = 1;

function receiveDir() {
  const d = path.join(app.getPath('downloads'), 'ContinuityDesk');
  fs.mkdirSync(d, { recursive: true });
  return d;
}

function walkFiles(p, base) {
  const st = fs.statSync(p);
  if (st.isFile()) return [{ abs: p, rel: base ? path.relative(base, p) : path.basename(p), size: st.size }];
  if (st.isDirectory()) {
    const root = base || path.dirname(p);
    return fs.readdirSync(p).flatMap((n) => (n.startsWith('.') ? [] : walkFiles(path.join(p, n), root)));
  }
  return [];
}

async function sendFiles(peerId, paths) {
  const peer = net.peers.get(peerId);
  if (!peer) return;
  const list = paths.flatMap((p) => { try { return walkFiles(p, null); } catch (_) { return []; } });
  for (const f of list) {
    const fid = crypto.randomBytes(8);
    const key = fid.toString('hex');
    const t = { dir: 'out', name: f.rel, size: f.size, done: 0, peerName: peer.name, state: '보내는 중' };
    transfers.set(key, t);
    peer.send({ t: 'file_offer', fid: key, name: f.rel.split(path.sep).join('/'), size: f.size });
    const head = Buffer.concat([Buffer.from([FILE_FRAME]), fid]);
    try {
      await new Promise((resolve, reject) => {
        const rs = fs.createReadStream(f.abs, { highWaterMark: 1024 * 1024 });
        rs.on('data', (chunk) => {
          if (!net.peers.has(peerId)) { rs.destroy(); return reject(new Error('연결 끊김')); }
          peer.sendBinary(Buffer.concat([head, chunk]));
          t.done += chunk.length;
          if (peer.buffered > 16 * 1024 * 1024) {
            rs.pause();
            const wait = setInterval(() => {
              if (peer.buffered < 4 * 1024 * 1024 || !net.peers.has(peerId)) { clearInterval(wait); rs.resume(); }
            }, 20);
          }
          throttledState();
        });
        rs.on('end', resolve);
        rs.on('error', reject);
      });
      peer.send({ t: 'file_end', fid: key });
      t.state = '완료';
    } catch (e) {
      t.state = '실패: ' + e.message;
      peer.send({ t: 'file_cancel', fid: key });
    }
    pushState();
  }
}

function safeRelPath(name) {
  const parts = String(name).split(/[\\/]+/).filter((s) => s && s !== '.' && s !== '..')
    .map((s) => s.replace(/[<>:"|?*\x00-\x1f]/g, '_'));
  return parts.length ? path.join(...parts) : 'file';
}

function uniquePath(p) {
  if (!fs.existsSync(p)) return p;
  const ext = path.extname(p), base = p.slice(0, p.length - ext.length);
  for (let i = 1; ; i++) { const c = `${base} (${i})${ext}`; if (!fs.existsSync(c)) return c; }
}

function onFileOffer(peer, msg) {
  if (!config.data.features.acceptFiles) { peer.send({ t: 'file_reject', fid: msg.fid }); return; }
  const target = uniquePath(path.join(receiveDir(), safeRelPath(msg.name)));
  fs.mkdirSync(path.dirname(target), { recursive: true });
  transfers.set(msg.fid, {
    dir: 'in', name: msg.name, size: msg.size, done: 0, peerName: peer.name,
    stream: fs.createWriteStream(target), path: target, state: '받는 중'
  });
  pushState();
}

function onBinary(peer, data) {
  if (data[0] !== FILE_FRAME || data.length < 9) return;
  const key = data.subarray(1, 9).toString('hex');
  const t = transfers.get(key);
  if (!t || !t.stream) return;
  const chunk = data.subarray(9);
  t.stream.write(chunk);
  t.done += chunk.length;
  throttledState();
}

function onFileEnd(peer, msg, cancelled) {
  const t = transfers.get(msg.fid);
  if (!t || !t.stream) return;
  t.stream.end();
  t.stream = null;
  if (cancelled) { t.state = '취소됨'; try { fs.unlinkSync(t.path); } catch (_) {} }
  else {
    t.state = '완료';
    if (Notification.isSupported()) {
      const n = new Notification({ title: 'ContinuityDesk 파일 받음', body: `${peer.name}: ${path.basename(t.path)}` });
      n.on('click', () => shell.showItemInFolder(t.path));
      n.show();
    }
  }
  pushState();
}

// ───────────────────────── 클립보드 공유 ─────────────────────────
let lastClip = '';
function clipPoll() {
  if (!config.data.features.clipboard || net.peers.size === 0) return;
  const text = clipboard.readText();
  if (text && text !== lastClip && text.length < 2 * 1024 * 1024) {
    lastClip = text;
    net.broadcast({ t: 'clip', text });
  }
}

// ───────────────────────── 메시지 처리 ─────────────────────────
function onPeerMessage(peer, msg) {
  switch (msg.t) {
    case 'info':
      peer.info = msg;
      ensureLayout();
      pushState();
      break;
    case 'layout':
      if (msg.ts > config.data.layoutTs) setLayout(msg.layout, msg.ts, true);
      break;
    case 'uc_enter':
      if (!config.data.features.universalControl) return;
      if (uc.active) ucReturn(null);
      ucRemote = { controller: peer.id, x: msg.x, y: msg.y };
      helper.move(msg.x, msg.y);
      pushState();
      break;
    case 'uc_in': onUcIn(peer, msg.e); break;
    case 'uc_leave':
      if (ucRemote && ucRemote.controller === peer.id) { ucRemote = null; helper.releaseAll(); pushState(); }
      break;
    case 'uc_edge': onUcEdge(peer, msg); break;
    case 'stream_request': onStreamRequest(peer, msg); break;
    case 'stream_stop': stopHostSession(msg.sid); break;
    case 'stream_info':
    case 'stream_error': {
      const v = viewerSessions.get(msg.sid);
      if (v && !v.win.isDestroyed()) v.win.webContents.send('stream-event', msg);
      break;
    }
    case 'signal': {
      const target = msg.to === 'host' ? hostSessions.get(msg.sid) : viewerSessions.get(msg.sid);
      if (target && target.peerId === peer.id && !target.win.isDestroyed()) target.win.webContents.send('signal', msg);
      break;
    }
    case 'rd_in': onRemoteDesktopInput(peer, msg); break;
    case 'clip':
      if (config.data.features.clipboard && typeof msg.text === 'string') { lastClip = msg.text; clipboard.writeText(msg.text); }
      break;
    case 'file_offer': onFileOffer(peer, msg); break;
    case 'file_end': onFileEnd(peer, msg, false); break;
    case 'file_cancel': onFileEnd(peer, msg, true); break;
    case 'file_reject': {
      const t = transfers.get(msg.fid);
      if (t) { t.state = '상대가 파일 받기를 꺼 두었습니다'; pushState(); }
      break;
    }
  }
}

function onPeerUp(peer) {
  peer.send(myInfo());
  peer.send({ t: 'layout', layout: config.data.layout, ts: config.data.layoutTs });
  pushState();
}

function onPeerDown(peer) {
  if (uc.target === peer.id) ucReturn(null);
  if (ucRemote && ucRemote.controller === peer.id) { ucRemote = null; helper.releaseAll(); }
  for (const [sid, s] of hostSessions) if (s.peerId === peer.id) stopHostSession(sid);
  for (const [, v] of viewerSessions) if (v.peerId === peer.id && !v.win.isDestroyed()) v.win.webContents.send('stream-event', { t: 'stream_error', message: '연결이 끊어졌습니다.' });
  pushState();
}

// ───────────────────────── 상태 → 화면 ─────────────────────────
function permissions() {
  if (process.platform !== 'darwin') return { screen: 'granted', accessibility: true };
  return {
    screen: systemPreferences.getMediaAccessStatus('screen'),
    accessibility: systemPreferences.isTrustedAccessibilityClient(false)
  };
}

function snapshot() {
  ensureLayout();
  const devices = [];
  const ids = new Set([...net.discovered.keys(), ...net.peers.keys(), ...Object.keys(config.data.trusted)]);
  for (const id of ids) {
    const d = net.discovered.get(id);
    const p = net.peers.get(id);
    devices.push({
      id,
      name: (p && p.name) || (d && d.name) || '알 수 없는 기기',
      os: (p && p.os) || (d && d.os) || '',
      online: !!(d || p),
      connected: !!p,
      trusted: !!config.data.trusted[id],
      addresses: d ? d.addresses : (p ? [p.addr] : []),
      info: p && p.info ? { displays: p.info.displays, bbox: p.info.bbox } : null
    });
  }
  devices.sort((a, b) => (b.connected - a.connected) || (b.online - a.online) || a.name.localeCompare(b.name));
  return {
    me: { id: config.data.id, name: config.data.name, pin: config.data.pin, os: process.platform, ips: localIPv4(), port: net.port, info: myInfo() },
    devices,
    layout: config.data.layout,
    features: config.data.features,
    quality: config.data.quality,
    uc: { active: uc.active, target: uc.target, remote: ucRemote ? ucRemote.controller : null },
    hosting: [...hostSessions.values()].map((s) => ({ peerId: s.peerId, virtual: !!s.vdId })),
    transfers: [...transfers.entries()].slice(-20).map(([fid, t]) => ({ fid, dir: t.dir, name: t.name, size: t.size, done: t.done, peerName: t.peerName, state: t.state, path: t.path })),
    helper: { available: helper.available, error: helper.error },
    perms: permissions(),
    receiveDir: receiveDir()
  };
}

let stateTimer = null;
function pushState() {
  if (stateTimer) return;
  stateTimer = setTimeout(() => {
    stateTimer = null;
    if (mainWin && !mainWin.isDestroyed()) mainWin.webContents.send('state', snapshot());
  }, 30);
}
let throttleT = 0;
function throttledState() { const n = Date.now(); if (n - throttleT > 250) { throttleT = n; pushState(); } }

// ───────────────────────── IPC ─────────────────────────
function setupIpc() {
  ipcMain.handle('get-state', () => snapshot());
  ipcMain.handle('connect', async (_e, target) => {
    try { await net.connectTo(target); return { ok: true }; } catch (e) { return { ok: false, error: String(e.message || e) }; }
  });
  ipcMain.handle('submit-pin', (_e, key, pin) => net.submitPin(key, pin));
  ipcMain.handle('cancel-pin', (_e, key) => net.cancelPin(key));
  ipcMain.handle('disconnect', (_e, id) => net.disconnect(id));
  ipcMain.handle('forget', (_e, id) => { net.forget(id); pushState(); });
  ipcMain.handle('view', (_e, id, mode, displayId) => openViewer(id, mode, displayId));
  ipcMain.handle('send-files', async (_e, id, paths) => {
    if (!paths || !paths.length) {
      const r = await dialog.showOpenDialog(mainWin, { properties: ['openFile', 'openDirectory', 'multiSelections'] });
      if (r.canceled) return;
      paths = r.filePaths;
    }
    sendFiles(id, paths);
  });
  ipcMain.handle('set-layout', (_e, layout) => setLayout(layout, Date.now(), false));
  ipcMain.handle('reset-layout', () => { config.data.layout = {}; ensureLayout(); setLayout(config.data.layout, Date.now(), false); });
  ipcMain.handle('set-features', (_e, f) => {
    Object.assign(config.data.features, f);
    if ('autoStart' in f) app.setLoginItemSettings({ openAtLogin: !!f.autoStart });
    config.save(); pushState();
  });
  ipcMain.handle('set-quality', (_e, q) => { Object.assign(config.data.quality, q); config.save(); pushState(); });
  ipcMain.handle('set-name', (_e, name) => {
    config.data.name = String(name).slice(0, 40) || os.hostname();
    config.save(); net.publish(); net.broadcast(myInfo()); pushState();
  });
  ipcMain.handle('new-pin', () => { config.data.pin = String(crypto.randomInt(0, 1000000)).padStart(6, '0'); config.save(); pushState(); });
  ipcMain.handle('open-path', (_e, p) => shell.openPath(p));
  ipcMain.handle('show-item', (_e, p) => shell.showItemInFolder(p));
  ipcMain.handle('open-url', (_e, u) => { if (/^(https:|x-apple\.systempreferences:|ms-settings:)/.test(u)) shell.openExternal(u); });
  ipcMain.handle('request-access', () => {
    if (process.platform === 'darwin') {
      systemPreferences.isTrustedAccessibilityClient(true);
      desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 1, height: 1 } }).catch(() => {});
    }
    setTimeout(pushState, 1000);
  });

  // 뷰어 창
  ipcMain.handle('viewer-init', (_e, sid) => {
    const v = viewerSessions.get(sid);
    if (!v) return null;
    const p = net.peers.get(v.peerId);
    return { peerName: p ? p.name : '', peerOs: p ? p.os : '', mode: v.mode, quality: config.data.quality, myOs: process.platform };
  });
  ipcMain.on('viewer-input', (_e, sid, ev) => {
    const v = viewerSessions.get(sid);
    const p = v && net.peers.get(v.peerId);
    if (p) p.send({ t: 'rd_in', sid, e: ev });
  });
  ipcMain.handle('viewer-files', (_e, sid, paths) => {
    const v = viewerSessions.get(sid);
    if (v) sendFiles(v.peerId, paths);
  });
  ipcMain.handle('viewer-retry', (_e, sid, override) => retryViewer(sid, override));
  ipcMain.handle('viewer-fullscreen', (e) => {
    const w = BrowserWindow.fromWebContents(e.sender);
    if (w) w.setFullScreen(!w.isFullScreen());
  });

  // 캡처 창(호스트)
  ipcMain.handle('capture-init', (_e, sid) => {
    const s = hostSessions.get(sid);
    if (!s) return null;
    return {
      sourceId: s.sourceId, quality: s.quality, px: s.px,
      audio: !!config.data.features.audio && process.platform === 'win32'
    };
  });

  // 시그널링 (양쪽 공통)
  ipcMain.on('signal', (_e, sid, role, kind, data) => {
    const sess = role === 'viewer' ? viewerSessions.get(sid) : hostSessions.get(sid);
    const p = sess && net.peers.get(sess.peerId);
    if (p) p.send({ t: 'signal', sid, to: role === 'viewer' ? 'host' : 'viewer', kind, data });
  });
}

// ───────────────────────── 창·트레이 ─────────────────────────
function createMainWindow() {
  mainWin = new BrowserWindow({
    width: 1040, height: 720, minWidth: 820, minHeight: 560, title: 'ContinuityDesk',
    backgroundColor: '#0f1420', autoHideMenuBar: true,
    icon: path.join(RES, 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'preload.js') }
  });
  mainWin.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  mainWin.on('close', (e) => {
    if (!app.isQuitting) { e.preventDefault(); mainWin.hide(); }
  });
}

function showMain() {
  if (!mainWin || mainWin.isDestroyed()) createMainWindow();
  mainWin.show(); mainWin.focus();
}

function createTray() {
  try {
    let img = nativeImage.createFromPath(path.join(RES, 'icon.png')).resize({ width: 18, height: 18 });
    tray = new Tray(img);
    tray.setToolTip('ContinuityDesk');
    tray.setContextMenu(Menu.buildFromTemplate([
      { label: 'ContinuityDesk 열기', click: showMain },
      { label: '조작 되돌리기 (Ctrl+Alt+K)', click: () => ucReturn(null) },
      { type: 'separator' },
      { label: '종료', click: () => { app.isQuitting = true; app.quit(); } }
    ]));
    tray.on('click', showMain);
  } catch (e) { console.warn('tray', e); }
}

// ───────────────────────── 시작 ─────────────────────────
app.whenReady().then(() => {
  config = new Config(app.getPath('userData'));
  helper = new Helper();
  helper.start();
  helper.on('event', onHelperEvent);

  net = new Network(config);
  net.on('changed', pushState);
  net.on('message', onPeerMessage);
  net.on('binary', onBinary);
  net.on('peer-up', onPeerUp);
  net.on('peer-down', onPeerDown);
  net.on('pin-required', (req) => { showMain(); mainWin.webContents.send('pin-required', req); });
  net.on('pin-shown', (peer) => {
    if (Notification.isSupported()) new Notification({ title: 'ContinuityDesk 연결 요청', body: `${peer.name}에서 연결을 요청합니다. PIN: ${config.data.pin}` }).show();
    pushState();
  });
  net.start();

  setupIpc();
  createMainWindow();
  createTray();

  const broadcastInfo = () => { net.broadcast(myInfo()); ensureLayout(); pushState(); };
  screen.on('display-added', broadcastInfo);
  screen.on('display-removed', broadcastInfo);
  screen.on('display-metrics-changed', broadcastInfo);

  // 잠자기에서 깨어나거나 네트워크가 바뀌면 바로 다시 연결
  powerMonitor.on('resume', () => setTimeout(() => net.reconnectNow(), 2000));
  powerMonitor.on('unlock-screen', () => net.reconnectNow());
  if (app.isPackaged) app.setLoginItemSettings({ openAtLogin: !!config.data.features.autoStart, openAsHidden: true });

  setInterval(ucPoll, 8);
  setInterval(clipPoll, 700);

  const hot = process.platform === 'darwin' ? 'Control+Alt+K' : 'Control+Alt+K';
  try { globalShortcut.register(hot, () => ucReturn(null)); } catch (_) {}

  app.on('activate', showMain);
});

app.on('second-instance', showMain);
app.on('before-quit', () => {
  app.isQuitting = true;
  if (uc.active) helper.grabStop();
  for (const sid of [...hostSessions.keys()]) stopHostSession(sid);
  try { net.stop(); } catch (_) {}
  helper.stop();
});
app.on('window-all-closed', (e) => { /* 트레이에서 계속 실행 */ });
