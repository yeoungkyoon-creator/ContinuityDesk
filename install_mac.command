#!/bin/bash
# Continuity(맥) 설치·업데이트: '문서/클로드/Continuity'에 Continuity.app 을 만듭니다.
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/Documents/클로드/Continuity"
echo "== Continuity 설치 =="
echo "설치 위치: $DEST"
mkdir -p "$DEST"
# 켜져 있으면 끄기 (업데이트)
pkill -f "$DEST/app.py" 2>/dev/null || true
for f in app.py node.py kvm.py proto.py webui.py plat_base.py plat_mac.py plat_win.py ble_peer.py ui.html view.html \
         requirements.txt requirements_mac.txt requirements_optional.txt AppIcon.icns README.md; do
  [ -f "$SRC/$f" ] && cp "$SRC/$f" "$DEST/"
done

PY=""
for p in "$HOME/.homebrew/bin/python3" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)' 2>/dev/null; then PY="$p"; break; fi
done
[ -z "$PY" ] && { echo "파이썬 3.9 이상이 없습니다. 'brew install python' 후 다시 실행하세요."; exit 1; }
echo "파이썬: $PY ($("$PY" --version))"
[ -x "$DEST/.venv/bin/python3" ] || "$PY" -m venv "$DEST/.venv"
"$DEST/.venv/bin/python3" -m pip install --upgrade pip -q
echo "부품 설치 중… (처음엔 2~3분)"
"$DEST/.venv/bin/python3" -m pip install -q -r "$DEST/requirements.txt" -r "$DEST/requirements_mac.txt"
"$DEST/.venv/bin/python3" -m pip install -q -r "$DEST/requirements_optional.txt" || echo "(블루투스 부품은 건너뜀 — 와이파이는 그대로 됩니다)"

APP="$DEST/Continuity.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$DEST/AppIcon.icns" "$APP/Contents/Resources/" 2>/dev/null || true
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Continuity</string>
  <key>CFBundleDisplayName</key><string>Continuity</string>
  <key>CFBundleIdentifier</key><string>life.hanmaum.continuity.mac</string>
  <key>CFBundleExecutable</key><string>Continuity</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>2.2</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>같은 와이파이의 서피스·폴드7을 찾아 연결합니다.</string>
  <key>NSBonjourServices</key><array><string>_continuity._tcp</string></array>
  <key>NSBluetoothAlwaysUsageDescription</key><string>와이파이가 없을 때 폴드7에 키보드·마우스 입력을 블루투스로 보냅니다.</string>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/Continuity" <<'RUN'
#!/bin/bash
DIR="$(cd "$(dirname "$0")/../../.." && pwd)"
exec "$DIR/.venv/bin/python3" "$DIR/app.py" "$@" >> "$HOME/Library/Logs/Continuity.log" 2>&1
RUN
chmod +x "$APP/Contents/MacOS/Continuity"
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true
touch "$APP"
echo ""
echo "✅ 설치 끝: $APP"
echo "   처음 실행하면 '로컬 네트워크'·'블루투스' 허용을 묻습니다 → 허용"
echo "   설정 화면의 '권한·문제 해결'에서 '손쉬운 사용'·'화면 기록'을 켜고 Continuity를 다시 여세요."
open "$APP"
