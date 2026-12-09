// 네이티브 도우미(ContinuityDeskHelper) 관리
//  - 입력 주입: 마우스 이동/버튼/휠, 키보드
//  - 입력 잡기(grab): 유니버설 컨트롤로 다른 컴퓨터를 조작하는 동안 내 입력을 가로채서 보냄
//  - 가상 디스플레이(맥): CGVirtualDisplay
const { app, screen } = require('electron');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');
const readline = require('readline');
const { EventEmitter } = require('events');

class Helper extends EventEmitter {
  constructor() {
    super();
    this.proc = null;
    this.pending = new Map();
    this.seq = 1;
    this.available = false;
    this.error = '';
  }

  binPath() {
    const name = process.platform === 'win32' ? 'ContinuityDeskHelper.exe' : 'ContinuityDeskHelper';
    if (app.isPackaged) return path.join(process.resourcesPath, name);
    const sub = process.platform === 'win32' ? 'win' : 'mac';
    return path.join(__dirname, '..', 'native', 'build', sub, name);
  }

  start() {
    if (process.platform !== 'darwin' && process.platform !== 'win32') {
      this.error = '이 운영체제는 입력 도우미를 지원하지 않습니다.';
      return;
    }
    const bin = this.binPath();
    if (!fs.existsSync(bin)) {
      this.error = `입력 도우미 파일이 없습니다: ${bin}`;
      console.warn(this.error);
      return;
    }
    this.proc = spawn(bin, [], { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
    this.available = true;
    const rl = readline.createInterface({ input: this.proc.stdout });
    rl.on('line', (line) => {
      let msg;
      try { msg = JSON.parse(line); } catch (_) { return; }
      if (msg.rid && this.pending.has(msg.rid)) {
        const { resolve } = this.pending.get(msg.rid);
        this.pending.delete(msg.rid);
        resolve(msg);
      } else if (msg.ev) {
        this.emit('event', msg);
      }
    });
    this.proc.stderr.on('data', (d) => console.warn('[helper]', d.toString().trim()));
    this.proc.on('exit', (code) => {
      this.available = false;
      this.proc = null;
      for (const { resolve } of this.pending.values()) resolve({ ok: false, error: 'helper exited' });
      this.pending.clear();
      console.warn('helper exited', code);
      // 비정상 종료 시 재시작
      if (!app.isQuitting) setTimeout(() => this.start(), 1500);
    });
  }

  send(obj) {
    if (!this.proc) return;
    try { this.proc.stdin.write(JSON.stringify(obj) + '\n'); } catch (_) {}
  }

  call(obj, timeout = 5000) {
    if (!this.proc) return Promise.resolve({ ok: false, error: this.error || '도우미 없음' });
    const rid = this.seq++;
    return new Promise((resolve) => {
      this.pending.set(rid, { resolve });
      this.send({ ...obj, rid });
      setTimeout(() => {
        if (this.pending.has(rid)) { this.pending.delete(rid); resolve({ ok: false, error: 'timeout' }); }
      }, timeout);
    });
  }

  // 좌표: Electron 화면 좌표(DIP/포인트). 윈도우는 실제 픽셀로 바꿔서 보냄
  toNative(x, y) {
    if (process.platform === 'win32') {
      const p = screen.dipToScreenPoint({ x: Math.round(x), y: Math.round(y) });
      return { x: p.x, y: p.y };
    }
    return { x, y };
  }

  move(x, y) { const p = this.toNative(x, y); this.send({ c: 'move', x: p.x, y: p.y }); }
  warp(x, y) { const p = this.toNative(x, y); this.send({ c: 'warp', x: p.x, y: p.y }); }
  button(b, down) { this.send({ c: 'btn', b, down: !!down }); }
  wheel(dx, dy) { this.send({ c: 'wheel', dx: Math.round(dx), dy: Math.round(dy) }); }
  key(code, down) { this.send({ c: 'key', code, down: !!down }); }
  releaseAll() { this.send({ c: 'release_all' }); }
  grabStart() { this.send({ c: 'grab_start' }); }
  grabStop() { this.send({ c: 'grab_stop' }); }
  createVirtualDisplay(opts) { return this.call({ c: 'vd_create', ...opts }, 8000); }
  destroyVirtualDisplay(id) { return this.call({ c: 'vd_destroy', id }); }
  permissions() { return this.call({ c: 'perm' }, 2000); }

  stop() {
    if (this.proc) { try { this.proc.kill(); } catch (_) {} }
  }
}

module.exports = { Helper };
