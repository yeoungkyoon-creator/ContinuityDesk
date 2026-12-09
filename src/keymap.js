// 맥 ↔ 윈도우 키 변환
//  - ⌘ ↔ Ctrl 자동 교체 (⌘C → Ctrl+C)
//  - 오른쪽 ⌘ → 한/영 (맥에서 윈도우를 조작할 때)
//  - 한/영(Lang1) → 맥에서는 도우미가 입력 소스 전환(Ctrl+Space)으로 처리
const SWAP = {
  MetaLeft: 'ControlLeft', ControlLeft: 'MetaLeft',
  MetaRight: 'ControlRight', ControlRight: 'MetaRight'
};

function mapKey(code, fromOs, toOs, features = {}) {
  if (!code) return null;
  const crossing = fromOs && toOs && fromOs !== toOs && (fromOs === 'darwin' || toOs === 'darwin');
  if (!crossing) return code;
  if (fromOs === 'darwin' && code === 'MetaRight' && features.rightCmdHangul) return 'Lang1';
  if (fromOs === 'darwin' && code === 'AltRight' && features.rightCmdHangul) return 'Lang2'; // 한자
  if (features.swapCmdCtrl && SWAP[code]) return SWAP[code];
  return code;
}

module.exports = { mapKey };
