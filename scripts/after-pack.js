// 맥: 정식 개발자 인증서가 없으므로 '임시 서명(ad-hoc)'을 해서
// 애플 실리콘 맥에서 "손상된 앱" 오류 없이 열리게 함
const { execSync } = require('child_process');
const path = require('path');

exports.default = async function afterPack(ctx) {
  if (ctx.electronPlatformName !== 'darwin') return;
  const app = path.join(ctx.appOutDir, `${ctx.packager.appInfo.productFilename}.app`);
  const helper = path.join(app, 'Contents', 'Resources', 'ContinuityDeskHelper');
  try { execSync(`codesign --force --sign - "${helper}"`, { stdio: 'inherit' }); } catch (_) {}
  execSync(`codesign --force --deep --sign - "${app}"`, { stdio: 'inherit' });
};
