"""플랫폼 공통 부분과, 시험용 가짜 플랫폼."""
import io
import os
import subprocess
import sys
import threading
import webbrowser

UI_PORT = 47830


class Injector:
    right_cmd_hangul = True

    def bounds(self): return (0, 0, 1920, 1080)
    def pos(self): return (0, 0)
    def warp(self, x, y): pass
    def warp_display(self, disp, x, y): pass
    def move(self, dx, dy, dragging): pass
    def button(self, btn, down): pass
    def scroll(self, dx, dy): pass
    def key(self, code, down, flags): pass
    def toggle_hangul(self): pass


class BasePlatform:
    os = "test"
    can_virtual_display = False
    injector = None

    def __init__(self):
        self._viewers = {}

    # 커서 숨기기 등 (이 컴퓨터가 다른 기기를 조작하기 시작/끝)
    def on_enter(self, along): pass
    def on_exit(self, side, along): pass

    def screen_size(self): return (1920, 1080)
    def clip_get(self): return None
    def clip_set(self, text): pass
    def notify(self, title, text): pass

    def grab_jpeg(self, display, maxw, q):
        import mss
        from PIL import Image
        with mss.mss() as s:
            mons = s.monitors
            mon = self._monitor_for(display, mons)
            shot = s.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if img.width > maxw:
            img = img.resize((maxw, int(img.height * maxw / img.width)), Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q)
        return buf.getvalue()

    def _monitor_for(self, display, mons):
        return mons[1] if len(mons) > 1 else mons[0]

    def open_url(self, url):
        webbrowser.open(url)

    def current_url(self):
        """보던 웹 페이지 주소 (기본: 클립보드에 복사한 주소)"""
        t = (self.clip_get() or "").strip()
        return t if t.startswith(("http://", "https://")) and " " not in t else None

    def create_virtual_display(self, w, h): raise RuntimeError("지원하지 않음")
    def destroy_virtual_display(self, d): pass

    # ── 창 열기: 설정 화면·화면 보기 창은 이 컴퓨터의 작은 웹 화면 ──
    def open_window(self, url, fullscreen=False, key=None):
        browser_app_window(url, fullscreen)

    def open_viewer(self, peer, mode, display=0):
        self.open_window(f"http://127.0.0.1:{UI_PORT}/view.html?peer={peer}&mode={mode}&display={display}",
                         fullscreen=(mode == "monitor"))

    def close_viewer(self, peer):
        # 보기 창은 연결 상태를 보고 스스로 닫힘
        pass

    # ── 컴퓨터 켤 때 자동 실행 ──
    def set_autostart(self, on):
        here = os.path.dirname(os.path.abspath(__file__))
        if sys.platform == "darwin":
            plist = os.path.expanduser("~/Library/LaunchAgents/life.hanmaum.continuity.plist")
            if on:
                app = os.path.join(here, "Continuity.app")
                os.makedirs(os.path.dirname(plist), exist_ok=True)
                with open(plist, "w") as f:
                    f.write(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>life.hanmaum.continuity</string>
<key>ProgramArguments</key><array><string>/usr/bin/open</string><string>-a</string><string>{app}</string><string>--args</string><string>--hidden</string></array>
<key>RunAtLoad</key><true/>
</dict></plist>""")
            elif os.path.exists(plist):
                os.remove(plist)
        elif os.name == "nt":
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                               winreg.KEY_SET_VALUE)
            try:
                if on:
                    if getattr(sys, "frozen", False):      # exe 판: Continuity.exe --hidden
                        cmd = f'"{sys.executable}" --hidden'
                    else:
                        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                        cmd = f'"{pyw}" "{os.path.join(here, "app.py")}" --hidden'
                    winreg.SetValueEx(k, "Continuity", 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(k, "Continuity")
                    except FileNotFoundError:
                        pass
            finally:
                winreg.CloseKey(k)

    def open_folder(self, path):
        if sys.platform == "darwin":
            subprocess.Popen(["open", path])
        elif os.name == "nt":
            os.startfile(path)  # noqa


def browser_app_window(url, fullscreen=False):
    """주소창 없는 앱 창으로 열기 (윈도우: Edge, 맥: Chrome → 없으면 Safari)"""
    try:
        if os.name == "nt":
            edge = None
            for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                      r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
                if os.path.exists(p):
                    edge = p
                    break
            if edge:
                args = [edge, f"--app={url}", "--new-window"]
                if fullscreen:
                    args.append("--start-fullscreen")
                subprocess.Popen(args)
                return
        elif sys.platform == "darwin":
            chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
            if os.path.exists(chrome):
                args = [chrome, f"--app={url}", "--new-window"]
                if fullscreen:
                    args.append("--start-fullscreen")
                subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            subprocess.Popen(["open", url])
            return
    except Exception:
        pass
    webbrowser.open(url)


class FakeInjector(Injector):
    """시험용: 받은 입력을 기록"""

    def __init__(self):
        self.x, self.y = 960, 540
        self.events = []

    def pos(self): return (self.x, self.y)
    def warp(self, x, y): self.x, self.y = x, y; self.events.append(("warp", round(x), round(y)))
    def warp_display(self, d, x, y): self.events.append(("abs", d, round(x, 2), round(y, 2)))
    def move(self, dx, dy, drag):
        self.x = max(0, min(1919, self.x + dx)); self.y = max(0, min(1079, self.y + dy))
        self.events.append(("move", dx, dy))
    def button(self, b, d): self.events.append(("btn", b, d))
    def scroll(self, dx, dy): self.events.append(("scroll", dx, dy))
    def key(self, c, d, f): self.events.append(("key", c, d, f))
    def toggle_hangul(self): self.events.append(("hangul",))


class FakePlatform(BasePlatform):
    os = "test"

    def __init__(self, name="fake", virtual=False):
        super().__init__()
        self.injector = FakeInjector()
        self.clip = None
        self.notes = []
        self.viewers = []
        self.can_virtual_display = virtual
        self._vd = 0

    def clip_get(self): return self.clip
    def clip_set(self, t): self.clip = t
    def open_url(self, url): self.viewers.append(("url", url))
    def notify(self, title, text): self.notes.append((title, text))
    def open_viewer(self, peer, mode, display=0): self.viewers.append((peer, mode, display))
    def open_window(self, url, fullscreen=False, key=None): self.viewers.append(("window", url))

    def grab_jpeg(self, display, maxw, q):
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (320, 200), (30, 60, 120))
        ImageDraw.Draw(img).text((10, 10), f"display {display}", fill=(255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q)
        return buf.getvalue()

    def create_virtual_display(self, w, h):
        self._vd += 1
        return 1000 + self._vd
