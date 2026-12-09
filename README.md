# ContinuityDesk

같은 공유기(와이파이·유선랜)에 연결된 **맥 · 윈도우 · 서피스(ARM64)**를 하나처럼 쓰는 앱입니다.

| 기능 | 설명 |
|---|---|
| 화면 보기 | 다른 컴퓨터 화면을 창으로 보고 마우스·키보드로 조작 (최대 4K · 144FPS, H.265/AV1/H.264 자동 선택) |
| 확장 모니터(가상화면) | 상대 컴퓨터에 보이지 않는 모니터를 만들어 이 컴퓨터를 두 번째 모니터로 사용 |
| 유니버설 컨트롤 | 마우스를 화면 끝으로 밀면 옆 컴퓨터로 넘어가고 키보드도 따라감. 3대 이상 연결 가능 |
| 화면 배치 | 맥 디스플레이 설정처럼 컴퓨터 화면을 끌어서 실제 책상 위치대로 배치 |
| 파일 전송 | 기기 카드나 화면 보기 창에 파일·폴더를 끌어다 놓기 → 받은 쪽 `다운로드/ContinuityDesk` |
| 클립보드 공유 | 한쪽에서 복사한 글자를 다른 쪽에서 붙여넣기 |
| HDR | 10비트 코덱(VP9 프로파일2·AV1·HEVC) 우선 사용 (기기가 지원할 때) |

## 설치 파일

GitHub 저장소의 **Releases → latest** 에서 내려받습니다.

- 맥(애플 실리콘 M1~M4): `ContinuityDesk-mac-arm64.dmg`
- 맥(인텔): `ContinuityDesk-mac-x64.dmg`
- 윈도우 일반 PC: `ContinuityDesk-Setup-x64.exe`
- 서피스 ARM64: `ContinuityDesk-Setup-arm64.exe`

## 처음 한 번

**맥**
1. dmg를 열고 ContinuityDesk를 응용 프로그램 폴더로 옮깁니다.
2. 처음 열 때 "확인되지 않은 개발자" 경고가 나오면 앱을 **오른쪽 클릭 → 열기 → 열기**.
   그래도 안 열리면 터미널에서 `xattr -cr /Applications/ContinuityDesk.app`
3. 시스템 설정 → 개인정보 보호 및 보안에서 ContinuityDesk를 **화면 기록**, **손쉬운 사용**에 켭니다. 켠 뒤 앱을 ⌘Q로 껐다가 다시 엽니다.

**윈도우 · 서피스**
1. 설치 파일 실행 → 파란 "Windows의 PC 보호" 창이 뜨면 **추가 정보 → 실행**.
2. 방화벽 허용 창이 뜨면 **허용**.
3. 확장 모니터로 쓰이려면(윈도우가 화면을 보내는 쪽일 때) [Virtual Display Driver](https://github.com/VirtualDrivers/Virtual-Display-Driver/releases)를 설치합니다.

## 쓰는 방법

1. 두 컴퓨터 모두 ContinuityDesk를 켭니다. 같은 공유기면 [기기] 탭에 자동으로 나타납니다.
2. **연결**을 누르고 상대 화면의 **PIN 6자리**를 입력합니다 (처음 한 번만).
3. [화면 배치] 탭에서 화면 위치를 맞추면, 마우스를 그 방향 끝으로 밀어 넘어갈 수 있습니다.
   - 돌아오기: 반대쪽 끝으로 밀거나 **Ctrl+Alt+K** (맥 키보드: Control+Option+K)
4. 서피스를 맥의 두 번째 모니터로: 서피스에서 맥 카드의 **확장 모니터로 쓰기**.

## 직접 빌드

`main` 브랜치에 올리면 GitHub Actions가 4가지 설치 파일을 자동으로 만듭니다 (`.github/workflows/build.yml`).

```
npm install
npm start          # 개발 실행 (입력 도우미는 native/build 에 빌드 필요)
```

구조: Electron(화면·네트워크·WebRTC) + 네이티브 입력 도우미(맥 Swift `native/mac`, 윈도우 C# `native/win`).
연결은 같은 네트워크 안에서 기기끼리 직접 이뤄지고 외부 서버를 거치지 않습니다 (TCP 47800, mDNS).
