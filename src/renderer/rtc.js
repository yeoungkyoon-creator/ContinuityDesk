// WebRTC 공통: 코덱 선택(4K/HDR), SDP 전송량 설정
window.RTC = (() => {
  const PRESET = { '1080p': [1920, 1080], '1440p': [2560, 1440], '4k': [3840, 2160] };

  function classify(c) {
    const m = c.mimeType.toLowerCase();
    const f = (c.sdpFmtpLine || '').toLowerCase();
    if (m === 'video/av1') return 'av1';
    if (m === 'video/h265' || m === 'video/hevc') return 'h265';
    if (m === 'video/vp9') return f.includes('profile-id=2') ? 'vp9-2' : 'vp9';
    if (m === 'video/h264') return 'h264';
    if (m === 'video/vp8') return 'vp8';
    return 'other'; // rtx, red, ulpfec, flexfec
  }

  function order(q) {
    if (q.codec && q.codec !== 'auto') {
      const main = q.codec === 'vp9' && q.hdr ? ['vp9-2', 'vp9'] : [q.codec];
      return [...main, 'h264', 'vp8'];
    }
    // 자동: 가장 안정적인 H.264 우선 (H.265는 크롬에서 아직 시험 기능이라 자동에서 제외)
    if (q.hdr) return ['vp9-2', 'av1', 'h264', 'vp9', 'vp8'];
    return ['h264', 'vp9', 'av1', 'vp8'];
  }

  function setCodecPrefs(transceiver, q) {
    try {
      const caps = RTCRtpSender.getCapabilities('video');
      if (!caps) return;
      const want = order(q);
      const picked = [];
      for (const kind of want) {
        let list = caps.codecs.filter((c) => classify(c) === kind);
        if (kind === 'h264') {
          // High 프로파일 우선 (4K에 유리)
          list.sort((a, b) => (/profile-level-id=64/i.test(b.sdpFmtpLine || '') ? 1 : 0) - (/profile-level-id=64/i.test(a.sdpFmtpLine || '') ? 1 : 0));
        }
        picked.push(...list);
      }
      picked.push(...caps.codecs.filter((c) => classify(c) === 'other'));
      if (picked.length) transceiver.setCodecPreferences(picked);
    } catch (e) { console.warn('codec prefs', e); }
  }

  // 같은 네트워크(LAN)에서는 처음부터 높은 전송량으로 시작
  function mungeSdp(sdp, q) {
    const maxKbps = Math.round((q.bitrate || 40) * 1000);
    const startKbps = Math.min(maxKbps, 8000); // 처음엔 낮게 시작해 손실 방지, 네트워크가 받쳐주면 자동으로 올라감
    const sections = sdp.split(/(?=^m=)/m);
    return sections.map((sec) => {
      if (!sec.startsWith('m=video')) return sec;
      const lines = sec.split('\r\n');
      const rtpmap = {};
      for (const l of lines) {
        const m = l.match(/^a=rtpmap:(\d+) ([^/]+)/);
        if (m) rtpmap[m[1]] = m[2].toLowerCase();
      }
      const media = Object.keys(rtpmap).filter((pt) => !['rtx', 'red', 'ulpfec', 'flexfec-03'].includes(rtpmap[pt]));
      const extra = `x-google-start-bitrate=${startKbps};x-google-min-bitrate=5000;x-google-max-bitrate=${maxKbps}`;
      const hasFmtp = new Set();
      let out = lines.map((l) => {
        const m = l.match(/^a=fmtp:(\d+) (.*)$/);
        if (m && media.includes(m[1])) { hasFmtp.add(m[1]); return l.includes('x-google') ? l : `${l};${extra}`; }
        return l;
      });
      const res = [];
      for (const l of out) {
        res.push(l);
        const m = l.match(/^a=rtpmap:(\d+) /);
        if (m && media.includes(m[1]) && !hasFmtp.has(m[1])) res.push(`a=fmtp:${m[1]} ${extra}`);
        if (l.startsWith('c=') && !out.some((x) => x.startsWith('b=AS:'))) res.push(`b=AS:${maxKbps}`);
      }
      return res.join('\r\n');
    }).join('');
  }

  return { PRESET, setCodecPrefs, mungeSdp, classify };
})();
