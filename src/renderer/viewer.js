// 화면을 받는 쪽(뷰어): 원격 화면 보기 + 마우스·키보드 조작 + 파일 끌어놓기
const sid = new URLSearchParams(location.search).get('sid');
const v = document.getElementById('v');
const msgBox = document.getElementById('msg');
const stats = document.getElementById('stats');
const bar = document.getElementById('bar');
let init = null;
let pc = null;
let gotFrames = false;
let retried = false;
const pressed = new Set();

const showMsg = (t) => { msgBox.style.display = t ? 'grid' : 'none'; if (t) msgBox.firstElementChild.innerHTML = t; };
const input = (e) => dl.send('viewer-input', sid, e);

(async () => {
  init = await dl.invoke('viewer-init', sid);
  if (!init) return;
  document.title = `${init.peerName} — ContinuityDesk`;
  document.getElementById('title').textContent = init.peerName + (init.mode === 'virtual' ? ' (확장 모니터)' : '');
  showMsg(init.mode === 'virtual' ? `${init.peerName}에 가상 모니터를 만드는 중…` : `${init.peerName} 화면에 연결 중…`);
})();

function newPc() {
  if (pc) try { pc.close(); } catch (_) {}
  gotFrames = false;
  pc = new RTCPeerConnection({ iceServers: [], bundlePolicy: 'max-bundle' });
  pc.ontrack = (e) => {
    try { e.receiver.playoutDelayHint = 0; } catch (_) {}
    try { e.receiver.jitterBufferTarget = 0; } catch (_) {}
    if (e.track.kind === 'video' || !v.srcObject) v.srcObject = e.streams[0] || new MediaStream([e.track]);
  };
  pc.onicecandidate = (e) => { if (e.candidate) dl.send('signal', sid, 'viewer', 'ice', e.candidate.toJSON()); };
  pc.onconnectionstatechange = () => {
    if (pc.connectionState === 'failed') showMsg('화면 연결이 끊어졌습니다.<br>같은 공유기에 연결되어 있는지 확인하세요.');
  };
}

dl.on('signal', async (m) => {
  try {
    if (m.kind === 'offer') {
      newPc();
      await pc.setRemoteDescription({ type: 'offer', sdp: m.data });
      const ans = await pc.createAnswer();
      ans.sdp = RTC.mungeSdp(ans.sdp, init ? init.quality : { bitrate: 40 });
      await pc.setLocalDescription(ans);
      dl.send('signal', sid, 'viewer', 'answer', pc.localDescription.sdp);
      watchdog();
    } else if (m.kind === 'ice' && pc) {
      await pc.addIceCandidate(m.data).catch(() => {});
    } else if (m.kind === 'error') {
      showMsg(m.data);
    }
  } catch (e) { showMsg('연결 오류: ' + (e.message || e)); }
});

dl.on('stream-event', (m) => {
  if (m.t === 'stream_info') document.getElementById('title').textContent = `${init ? init.peerName : ''} · ${m.name} (${m.w}×${m.h})`;
  if (m.t === 'stream_error') showMsg(m.message);
});

// 6초 안에 화면이 안 나오면 호환 모드(H.264, HDR 끔)로 다시 연결
function watchdog() {
  setTimeout(async () => {
    if (gotFrames || retried || !pc) return;
    const st = await pc.getStats();
    let decoded = 0;
    st.forEach((r) => { if (r.type === 'inbound-rtp' && r.kind === 'video') decoded = r.framesDecoded || 0; });
    if (decoded > 0) return;
    retried = true;
    showMsg('화면이 나오지 않아 호환 모드(H.264)로 다시 연결합니다…');
    dl.invoke('viewer-retry', sid, { codec: 'h264', hdr: false });
  }, 6000);
}

v.addEventListener('loadeddata', () => { gotFrames = true; showMsg(''); v.focus(); });
v.addEventListener('resize', () => { gotFrames = true; showMsg(''); });

// ── 마우스 ──
function norm(e) {
  const r = v.getBoundingClientRect();
  const vw = v.videoWidth || r.width, vh = v.videoHeight || r.height;
  const s = Math.min(r.width / vw, r.height / vh);
  const cw = vw * s, ch = vh * s;
  const ox = r.left + (r.width - cw) / 2, oy = r.top + (r.height - ch) / 2;
  return { nx: Math.min(Math.max((e.clientX - ox) / cw, 0), 1), ny: Math.min(Math.max((e.clientY - oy) / ch, 0), 1) };
}
let lastMove = 0, pendingMove = null;
v.addEventListener('pointermove', (e) => {
  pendingMove = norm(e);
  const now = performance.now();
  if (now - lastMove >= 4) { lastMove = now; input({ k: 'abs', ...pendingMove }); pendingMove = null; }
  else requestAnimationFrame(() => { if (pendingMove) { input({ k: 'abs', ...pendingMove }); pendingMove = null; } });
});
v.addEventListener('pointerdown', (e) => { v.focus(); v.setPointerCapture(e.pointerId); input({ k: 'abs', ...norm(e) }); input({ k: 'btn', b: e.button, down: true }); e.preventDefault(); });
v.addEventListener('pointerup', (e) => { input({ k: 'abs', ...norm(e) }); input({ k: 'btn', b: e.button, down: false }); e.preventDefault(); });
v.addEventListener('contextmenu', (e) => e.preventDefault());
v.addEventListener('wheel', (e) => {
  e.preventDefault();
  const mul = e.deltaMode === 1 ? 40 : e.deltaMode === 2 ? 400 : 1;
  input({ k: 'wheel', dx: e.deltaX * mul, dy: e.deltaY * mul });
}, { passive: false });

// ── 키보드 ──
window.addEventListener('keydown', (e) => {
  if (!e.code) return;
  e.preventDefault();
  pressed.add(e.code);
  input({ k: 'key', code: e.code, down: true });
}, true);
window.addEventListener('keyup', (e) => {
  if (!e.code) return;
  e.preventDefault();
  pressed.delete(e.code);
  input({ k: 'key', code: e.code, down: false });
}, true);
window.addEventListener('blur', () => {
  for (const c of pressed) input({ k: 'key', code: c, down: false });
  pressed.clear();
});

// ── 위쪽 도구 막대 ──
let hideT = null;
const showBar = () => { bar.classList.add('show'); clearTimeout(hideT); hideT = setTimeout(() => bar.classList.remove('show'), 2500); };
document.getElementById('hot').addEventListener('mouseenter', showBar);
bar.addEventListener('mouseenter', () => clearTimeout(hideT));
bar.addEventListener('mouseleave', showBar);
showBar();
document.getElementById('bFull').onclick = () => dl.invoke('viewer-fullscreen');
document.getElementById('bClose').onclick = () => window.close();
document.getElementById('bStats').onclick = () => { stats.style.display = stats.style.display === 'block' ? 'none' : 'block'; };
document.getElementById('bFiles').onclick = () => {
  const inp = document.createElement('input');
  inp.type = 'file'; inp.multiple = true;
  inp.onchange = () => { const paths = [...inp.files].map((f) => dl.filePath(f)).filter(Boolean); if (paths.length) dl.invoke('viewer-files', sid, paths); };
  inp.click();
};

// ── 파일 끌어놓기 ──
const drop = document.getElementById('drop');
window.addEventListener('dragover', (e) => { e.preventDefault(); drop.style.display = 'flex'; });
window.addEventListener('dragleave', (e) => { if (!e.relatedTarget) drop.style.display = 'none'; });
window.addEventListener('drop', (e) => {
  e.preventDefault(); drop.style.display = 'none';
  const paths = [...e.dataTransfer.files].map((f) => dl.filePath(f)).filter(Boolean);
  if (paths.length) dl.invoke('viewer-files', sid, paths);
});

// ── 화질 정보 ──
let lastBytes = 0, lastT = 0;
setInterval(async () => {
  if (!pc || stats.style.display !== 'block') return;
  const st = await pc.getStats();
  let inb = null, codec = '', rtt = 0;
  const codecs = {};
  st.forEach((r) => {
    if (r.type === 'codec') codecs[r.id] = r.mimeType + (r.sdpFmtpLine && /profile-id=2/.test(r.sdpFmtpLine) ? ' (10비트)' : '');
    if (r.type === 'inbound-rtp' && r.kind === 'video') inb = r;
    if (r.type === 'candidate-pair' && r.nominated && r.state === 'succeeded') rtt = r.currentRoundTripTime || 0;
  });
  if (!inb) return;
  codec = codecs[inb.codecId] || '';
  const now = performance.now();
  const mbps = lastT ? ((inb.bytesReceived - lastBytes) * 8) / ((now - lastT) / 1000) / 1e6 : 0;
  lastBytes = inb.bytesReceived; lastT = now;
  const jb = inb.jitterBufferEmittedCount ? (inb.jitterBufferDelay / inb.jitterBufferEmittedCount) * 1000 : 0;
  stats.textContent =
    `해상도  ${inb.frameWidth || 0}×${inb.frameHeight || 0}\n` +
    `프레임  ${Math.round(inb.framesPerSecond || 0)} FPS\n` +
    `전송량  ${mbps.toFixed(1)} Mbps\n` +
    `코덱    ${codec.replace('video/', '')}\n` +
    `지연    네트워크 ${(rtt * 1000).toFixed(0)}ms · 버퍼 ${jb.toFixed(0)}ms\n` +
    `손실    ${inb.packetsLost || 0} 패킷`;
}, 1000);
