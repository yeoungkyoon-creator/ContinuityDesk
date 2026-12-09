// 기기 검색(Bonjour/mDNS) + 연결(WebSocket) + PIN 페어링
const { WebSocketServer, WebSocket } = require('ws');
const { Bonjour } = require('bonjour-service');
const crypto = require('crypto');
const os = require('os');
const { EventEmitter } = require('events');

const BASE_PORT = 47800;
const PROTO = 1;

function localIPv4() {
  const out = [];
  for (const list of Object.values(os.networkInterfaces())) {
    for (const a of list || []) {
      if (a.family === 'IPv4' && !a.internal) out.push(a.address);
    }
  }
  return out;
}

class Peer extends EventEmitter {
  constructor(ws, outbound) {
    super();
    this.ws = ws;
    this.outbound = outbound;
    this.id = null;
    this.name = '';
    this.os = '';
    this.info = null;      // {displays, bbox}
    this.ready = false;
    this.addr = '';
    this.pinTries = 0;
  }
  send(obj) {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(obj));
  }
  sendBinary(buf) {
    if (this.ws.readyState === WebSocket.OPEN) this.ws.send(buf, { binary: true });
  }
  get buffered() { return this.ws.bufferedAmount; }
  close() { try { this.ws.close(); } catch (_) {} }
}

class Network extends EventEmitter {
  constructor(config) {
    super();
    this.config = config;
    this.peers = new Map();        // id -> Peer (준비 완료)
    this.discovered = new Map();   // id -> {id, name, os, addresses, port, lastSeen}
    this.pendingPin = new Map();   // key -> Peer (PIN 입력 대기 중인 나가는 연결)
    this.port = BASE_PORT;
  }

  get me() { return this.config.data; }

  start() {
    this.listen(BASE_PORT, 0);
    this.bonjour = new Bonjour();
    this.connecting = new Set();
    this.lostAt = {};
    // 연결 유지: 5초마다 끊긴 기기 다시 연결 + 살아 있는지 확인
    this.keepTimer = setInterval(() => { this.heartbeat(); this.reconnectTick(); }, 5000);
  }

  // 15초 동안 응답이 없으면 끊긴 것으로 보고 정리 (잠자기·와이파이 끊김 대비)
  heartbeat() {
    const all = this.wss ? [...this.wss.clients] : [];
    for (const p of this.peers.values()) if (!all.includes(p.ws)) all.push(p.ws);
    for (const ws of all) {
      if (ws.readyState !== WebSocket.OPEN) continue;
      if (!ws._dlHooked) { ws._dlHooked = true; ws._dlMissed = 0; ws.on('pong', () => { ws._dlMissed = 0; }); }
      if (++ws._dlMissed > 3) { ws.terminate(); continue; }
      try { ws.ping(); } catch (_) {}
    }
  }

  // 페어링된 기기 중 연결 안 된 기기에 다시 연결
  reconnectTick() {
    const now = Date.now();
    const saved = this.me.lastAddr || {};
    for (const id of Object.keys(this.me.trusted)) {
      if (this.peers.has(id) || this.connecting.has(id)) { delete this.lostAt[id]; continue; }
      if (!this.lostAt[id]) this.lostAt[id] = now;
      // 동시 연결 방지: id가 작은 쪽이 먼저 걸고, 20초 넘게 안 붙으면 양쪽 모두 시도
      if (this.me.id > id && now - this.lostAt[id] < 20000) continue;
      const targets = [];
      const d = this.discovered.get(id);
      if (d) for (const a of d.addresses) targets.push({ host: a, port: d.port });
      if (saved[id] && !targets.some((t) => t.host === saved[id].host)) {
        targets.push({ host: saved[id].host, port: (d && d.port) || saved[id].port || BASE_PORT });
      }
      if (!targets.length) continue;
      this.connecting.add(id);
      this.dialAny(targets, id).catch(() => {}).finally(() => this.connecting.delete(id));
    }
  }

  reconnectNow() {
    for (const id of Object.keys(this.lostAt)) this.lostAt[id] = 1;
    try { this.browser && this.browser.update(); } catch (_) {}
    this.reconnectTick();
  }

  listen(port, attempt) {
    const wss = new WebSocketServer({ port, perMessageDeflate: false, maxPayload: 64 * 1024 * 1024 });
    wss.on('listening', () => {
      this.wss = wss;
      this.port = port;
      this.publish();
      this.browse();
      this.emit('changed');
    });
    wss.on('error', (e) => {
      if (e.code === 'EADDRINUSE' && attempt < 10) this.listen(port + 1, attempt + 1);
      else console.error('server error', e);
    });
    wss.on('connection', (ws, req) => {
      const peer = new Peer(ws, false);
      peer.addr = (req.socket.remoteAddress || '').replace('::ffff:', '');
      this.attach(peer);
    });
  }

  publish() {
    try {
      if (this.service) this.service.stop();
      this.service = this.bonjour.publish({
        name: `${this.me.name}-${this.me.id.slice(0, 4)}`,
        type: 'continuitydesk',
        port: this.port,
        txt: { id: this.me.id, name: this.me.name, os: process.platform, v: String(PROTO) }
      });
    } catch (e) { console.error('publish', e); }
  }

  browse() {
    if (this.browser) return;
    this.browser = this.bonjour.find({ type: 'continuitydesk' });
    this.browser.on('up', (svc) => this.onService(svc));
    this.browser.on('down', (svc) => {
      const id = svc.txt && svc.txt.id;
      if (id && this.discovered.has(id)) { this.discovered.delete(id); this.emit('changed'); }
    });
    // 주기적으로 다시 찾기
    this.browseTimer = setInterval(() => { try { this.browser.update(); } catch (_) {} }, 15000);
  }

  onService(svc) {
    const txt = svc.txt || {};
    if (!txt.id || txt.id === this.me.id) return;
    const addresses = (svc.addresses || []).filter((a) => /^\d+\.\d+\.\d+\.\d+$/.test(a));
    if (svc.referer && svc.referer.address && !addresses.includes(svc.referer.address)) addresses.unshift(svc.referer.address);
    this.discovered.set(txt.id, {
      id: txt.id, name: txt.name || svc.name, os: txt.os || '', addresses, port: svc.port, lastSeen: Date.now()
    });
    this.emit('changed');
    // 이미 페어링된 기기면 자동 연결 (동시 연결 방지: id가 작은 쪽이 먼저)
    if (this.me.trusted[txt.id] && !this.peers.has(txt.id) && this.me.id < txt.id) {
      this.connectTo(txt.id).catch(() => {});
    }
  }

  async connectTo(idOrAddr, port) {
    let targets = [];
    let knownId = null;
    if (this.discovered.has(idOrAddr)) {
      const d = this.discovered.get(idOrAddr);
      knownId = d.id;
      targets = d.addresses.map((a) => ({ host: a, port: d.port }));
    } else {
      const [h, p] = String(idOrAddr).split(':');
      targets = [{ host: h, port: Number(port || p || BASE_PORT) }];
    }
    if (knownId && this.peers.has(knownId)) return;
    return this.dialAny(targets, knownId);
  }

  async dialAny(targets, knownId) {
    let lastErr;
    for (const t of targets) {
      try { await this.dial(t.host, t.port, knownId); return; } catch (e) { lastErr = e; }
    }
    throw lastErr || new Error('연결할 주소가 없습니다');
  }

  dial(host, port, knownId) {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(`ws://${host}:${port}`, { perMessageDeflate: false, handshakeTimeout: 4000, maxPayload: 64 * 1024 * 1024 });
      let opened = false;
      ws._dlPort = port;
      ws.once('open', () => {
        opened = true;
        const peer = new Peer(ws, true);
        peer.addr = host;
        this.attach(peer);
        peer.send({
          t: 'hello', v: PROTO, id: this.me.id, name: this.me.name, os: process.platform,
          token: knownId ? this.me.trusted[knownId] : undefined
        });
        resolve(peer);
      });
      ws.once('error', (e) => { if (!opened) reject(e); });
    });
  }

  attach(peer) {
    peer.ws.on('message', (data, isBinary) => {
      if (isBinary) { if (peer.ready) this.emit('binary', peer, data); return; }
      let msg;
      try { msg = JSON.parse(data.toString()); } catch (_) { return; }
      this.handle(peer, msg);
    });
    peer.ws.on('close', () => {
      if (peer.id && this.peers.get(peer.id) === peer) {
        this.peers.delete(peer.id);
        this.emit('peer-down', peer);
      }
      for (const [k, p] of this.pendingPin) if (p === peer) this.pendingPin.delete(k);
      this.emit('changed');
    });
    peer.ws.on('error', () => {});
  }

  handle(peer, msg) {
    if (!peer.ready) return this.handshake(peer, msg);
    this.emit('message', peer, msg);
  }

  handshake(peer, msg) {
    const me = this.me;
    // --- 받는 쪽(서버) ---
    if (msg.t === 'hello' && !peer.outbound) {
      if (msg.id === me.id) return peer.close();
      peer.id = msg.id; peer.name = msg.name; peer.os = msg.os;
      if (me.trusted[msg.id] && msg.token && msg.token === me.trusted[msg.id]) {
        return this.accept(peer, me.trusted[msg.id]);
      }
      peer.send({ t: 'need_pin', id: me.id, name: me.name });
      this.emit('pin-shown', peer);
      return;
    }
    if (msg.t === 'pin' && !peer.outbound && peer.id) {
      if (String(msg.pin) === String(me.pin)) {
        const token = crypto.randomBytes(24).toString('hex');
        me.trusted[peer.id] = token;
        this.config.save();
        return this.accept(peer, token);
      }
      peer.pinTries++;
      peer.send({ t: 'pin_bad', left: 3 - peer.pinTries });
      if (peer.pinTries >= 3) peer.close();
      return;
    }
    // --- 거는 쪽(클라이언트) ---
    if (msg.t === 'need_pin' && peer.outbound) {
      peer.id = msg.id; peer.name = msg.name;
      // IP 주소로 직접 연결한 경우: 이미 페어링된 기기면 저장된 토큰으로 다시 인사
      if (me.trusted[msg.id] && !peer.triedToken) {
        peer.triedToken = true;
        peer.send({ t: 'hello', v: PROTO, id: me.id, name: me.name, os: process.platform, token: me.trusted[msg.id] });
        return;
      }
      const key = crypto.randomBytes(6).toString('hex');
      this.pendingPin.set(key, peer);
      this.emit('pin-required', { key, name: msg.name, addr: peer.addr });
      return;
    }
    if (msg.t === 'pin_bad' && peer.outbound) {
      const key = crypto.randomBytes(6).toString('hex');
      this.pendingPin.set(key, peer);
      this.emit('pin-required', { key, name: peer.name, addr: peer.addr, wrong: true, left: msg.left });
      return;
    }
    if (msg.t === 'welcome' && peer.outbound) {
      peer.id = msg.id; peer.name = msg.name; peer.os = msg.os;
      if (msg.token) { me.trusted[msg.id] = msg.token; this.config.save(); }
      this.markReady(peer);
    }
  }

  submitPin(key, pin) {
    const peer = this.pendingPin.get(key);
    if (!peer) return false;
    this.pendingPin.delete(key);
    peer.send({ t: 'pin', pin: String(pin).trim() });
    return true;
  }

  cancelPin(key) {
    const peer = this.pendingPin.get(key);
    if (peer) { this.pendingPin.delete(key); peer.close(); }
  }

  accept(peer, token) {
    peer.send({ t: 'welcome', id: this.me.id, name: this.me.name, os: process.platform, token });
    this.markReady(peer);
  }

  markReady(peer) {
    const existing = this.peers.get(peer.id);
    if (existing && existing !== peer) {
      // 중복 연결: 기존 연결 유지
      peer.close();
      return;
    }
    peer.ready = true;
    this.peers.set(peer.id, peer);
    // 마지막으로 연결된 주소 기억 (검색이 안 될 때도 다시 연결할 수 있게)
    if ((peer.addr && !/^127\./.test(peer.addr)) || peer.outbound) {
      this.me.lastAddr = this.me.lastAddr || {};
      const prev = this.me.lastAddr[peer.id] || {};
      this.me.lastAddr[peer.id] = { host: peer.addr, port: peer.outbound ? peer.ws._dlPort : prev.port };
      this.config.save();
    }
    this.emit('peer-up', peer);
    this.emit('changed');
  }

  disconnect(id) {
    const p = this.peers.get(id);
    if (p) p.close();
  }

  forget(id) {
    delete this.me.trusted[id];
    if (this.me.lastAddr) delete this.me.lastAddr[id];
    this.config.save();
    this.disconnect(id);
  }

  broadcast(obj) {
    for (const p of this.peers.values()) p.send(obj);
  }

  stop() {
    try { this.service && this.service.stop(); } catch (_) {}
    try { this.bonjour && this.bonjour.destroy(); } catch (_) {}
    try { this.wss && this.wss.close(); } catch (_) {}
    clearInterval(this.browseTimer);
    clearInterval(this.keepTimer);
  }
}

module.exports = { Network, localIPv4, BASE_PORT };
