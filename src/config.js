// 설정 저장 (userData/config.json)
const fs = require('fs');
const path = require('path');
const os = require('os');
const crypto = require('crypto');

const DEFAULTS = {
  id: '',
  name: '',
  pin: '',
  trusted: {},
  lastAddr: {},         // 기기 id -> 마지막으로 연결된 주소          // 상대 기기 id -> 토큰 (한 번 PIN으로 연결하면 저장)
  layout: {},           // 기기 id -> {x, y, w, h}  (화면 배치, 단위: 포인트)
  layoutTs: 0,
  features: {
    universalControl: true,  // 마우스·키보드 공유 (가장자리로 넘어가기)
    clipboard: true,         // 클립보드 공유
    acceptFiles: true,       // 파일 받기
    swapCmdCtrl: true,       // 맥↔윈도우 ⌘/Ctrl 자동 교체
    rightCmdHangul: true,    // 오른쪽 ⌘ = 한/영
    audio: true,             // 소리 전송 (윈도우 호스트)
    edgeDelay: 0,            // 가장자리 머무름(ms) — 실수로 넘어가는 것 방지
    mouseSpeed: 1.5,         // 유니버설 컨트롤로 넘어갔을 때 마우스 속도 배수
    autoStart: true          // 컴퓨터를 켜면 자동 실행 → 항상 연결 유지
  },
  quality: {
    resolution: '1440p',     // 1080p | 1440p | 4k | native
    fps: 60,                 // 30 | 60 | 120 | 144
    bitrate: 40,             // Mbps
    codec: 'auto',           // auto | h264 | h265 | av1 | vp9
    hdr: false,              // 10비트(HDR) 코덱 우선
    mode: 'detail'           // detail(선명, 글자) | motion(부드러움, 영상·게임)
  }
};

function deepMerge(base, extra) {
  const out = Array.isArray(base) ? [...base] : { ...base };
  for (const [k, v] of Object.entries(extra || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v) && base[k] && typeof base[k] === 'object') {
      out[k] = deepMerge(base[k], v);
    } else {
      out[k] = v;
    }
  }
  return out;
}

class Config {
  constructor(dir) {
    this.file = path.join(dir, 'config.json');
    let saved = {};
    try { saved = JSON.parse(fs.readFileSync(this.file, 'utf8')); } catch (_) {}
    this.data = deepMerge(DEFAULTS, saved);
    if (!this.data.id) this.data.id = crypto.randomUUID();
    if (!this.data.name) this.data.name = os.hostname().replace(/\.local$/, '');
    // 0.1.1 업데이트: 화면 깨짐 대책 — 기존 설정도 안정적인 값으로 한 번 바꿔 줌
    if ((this.data.settingsVersion || 0) < 2) {
      this.data.quality.codec = 'auto';
      this.data.quality.hdr = false;
      this.data.quality.mode = 'detail';
      if (this.data.quality.resolution === '4k') this.data.quality.resolution = '1440p';
      if (this.data.quality.fps > 60) this.data.quality.fps = 60;
      this.data.settingsVersion = 2;
    }
    if (!this.data.pin) this.data.pin = String(crypto.randomInt(0, 1000000)).padStart(6, '0');
    this.save();
  }
  save() {
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      fs.writeFileSync(this.file, JSON.stringify(this.data, null, 2));
    } catch (e) { console.error('config save', e); }
  }
}

module.exports = { Config };
