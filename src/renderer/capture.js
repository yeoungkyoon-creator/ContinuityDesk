// 화면을 보내는 쪽(호스트): 화면 캡처 → WebRTC 전송
const sid = new URLSearchParams(location.search).get('sid');
const sig = (kind, data) => dl.send('signal', sid, 'host', kind, data);

(async () => {
  const cfg = await dl.invoke('capture-init', sid);
  if (!cfg) return window.close();
  const q = cfg.quality;
  const fps = Number(q.fps) || 60;

  // 해상도: 프리셋과 원본 중 작은 쪽 (비율 유지)
  let [mw, mh] = RTC.PRESET[q.resolution] || [cfg.px.w, cfg.px.h];
  const s = Math.min(1, mw / cfg.px.w, mh / cfg.px.h);
  const w = Math.round(cfg.px.w * s), h = Math.round(cfg.px.h * s);

  const video = {
    mandatory: {
      chromeMediaSource: 'desktop', chromeMediaSourceId: cfg.sourceId,
      maxWidth: w, maxHeight: h, minWidth: Math.min(w, 640), minHeight: Math.min(h, 360),
      maxFrameRate: fps, minFrameRate: Math.min(fps, 50)
    }
  };
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: cfg.audio ? { mandatory: { chromeMediaSource: 'desktop' } } : false, video });
  } catch (e) {
    if (!cfg.audio) throw e;
    stream = await navigator.mediaDevices.getUserMedia({ audio: false, video });
  }
  const track = stream.getVideoTracks()[0];
  // 'text' = 문서·글자용 화면공유 모드: 바뀐 글자를 빨리 선명하게 다듬음
  track.contentHint = q.mode === 'motion' ? 'motion' : 'detail';
  track.onended = () => window.close();

  const pc = new RTCPeerConnection({ iceServers: [], bundlePolicy: 'max-bundle' });
  const tr = pc.addTransceiver(track, {
    direction: 'sendonly', streams: [stream],
    sendEncodings: [{ maxBitrate: q.bitrate * 1e6, maxFramerate: fps, scaleResolutionDownBy: 1, priority: 'high', networkPriority: 'high' }]
  });
  RTC.setCodecPrefs(tr, q);
  for (const a of stream.getAudioTracks()) pc.addTransceiver(a, { direction: 'sendonly', streams: [stream] });

  pc.onicecandidate = (e) => { if (e.candidate) sig('ice', e.candidate.toJSON()); };
  pc.onconnectionstatechange = () => {
    if (pc.connectionState === 'failed') sig('error', '화면 연결이 끊어졌습니다 (네트워크 확인).');
  };

  dl.on('signal', async (m) => {
    try {
      if (m.kind === 'answer') {
        await pc.setRemoteDescription({ type: 'answer', sdp: m.data });
        const p = tr.sender.getParameters();
        // 선명 모드도 프레임을 지나치게 떨어뜨리지 않도록 'balanced' (커서가 끊기지 않게)
        p.degradationPreference = q.mode === 'motion' ? 'maintain-framerate' : 'balanced';
        if (p.encodings && p.encodings[0]) {
          p.encodings[0].maxBitrate = q.bitrate * 1e6;
          p.encodings[0].maxFramerate = fps;
        }
        await tr.sender.setParameters(p).catch(() => {});
      } else if (m.kind === 'ice') {
        await pc.addIceCandidate(m.data).catch(() => {});
      }
    } catch (e) { sig('error', String(e.message || e)); }
  });

  const offer = await pc.createOffer();
  offer.sdp = RTC.mungeSdp(offer.sdp, q);
  await pc.setLocalDescription(offer);
  sig('offer', pc.localDescription.sdp);
})().catch((e) => {
  sig('error', '화면을 캡처하지 못했습니다: ' + (e.message || e) + (dl.platform === 'darwin' ? ' (맥: 화면 기록 권한 확인)' : ''));
  setTimeout(() => window.close(), 500);
});
