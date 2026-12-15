"""윈도우(서피스 ARM 포함) 전용: 저수준 훅으로 입력 가로채기, SendInput 으로 재현, 커서 숨기기, 클립보드, 알림."""
import ctypes
import ctypes.wintypes as W
import os
import subprocess
import threading
import time

from plat_base import BasePlatform, Injector
from proto import F_CMD, F_CTRL, F_OPT, F_SHIFT, MAC_TO_VK, VK_TO_MAC

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

try:  # 화면 배율과 관계없이 실제 픽셀 좌표 쓰기
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

MAGIC = 0x0C0471
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", W.DWORD), ("u", _U)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", W.POINT), ("mouseData", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", W.DWORD), ("scanCode", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
user32.SetWindowsHookExW.restype = W.HHOOK
user32.CallNextHookEx.argtypes = [W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]

M_MOVE, M_LDOWN, M_LUP, M_RDOWN, M_RUP, M_MDOWN, M_MUP = 0x1, 0x2, 0x4, 0x8, 0x10, 0x20, 0x40
M_WHEEL, M_HWHEEL, M_ABS, M_VDESK = 0x800, 0x1000, 0x8000, 0x4000
K_EXT, K_UP = 0x1, 0x2
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0xA3, 0xA5, 0x5B, 0x5C, 0x6F, 0x15, 0x19}


def vscreen():
    l = user32.GetSystemMetrics(76); t = user32.GetSystemMetrics(77)
    w = user32.GetSystemMetrics(78); h = user32.GetSystemMetrics(79)
    return l, t, l + w, t + h


def cursor():
    p = W.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags, dx=0, dy=0, data=0):
    i = INPUT(type=0)
    i.u.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, MAGIC)
    return i


def _key(vk, up):
    i = INPUT(type=1)
    scan = user32.MapVirtualKeyW(vk, 0)
    fl = (K_UP if up else 0) | (K_EXT if vk in EXTENDED else 0)
    i.u.ki = KEYBDINPUT(vk, scan, fl, 0, MAGIC)
    return i


class WinInjector(Injector):
    def __init__(self):
        self._b = vscreen()
        self._bt = 0
        self.btns = set()

    def bounds(self):
        now = time.monotonic()
        if now - self._bt > 2:
            self._b, self._bt = vscreen(), now
        return self._b

    def pos(self):
        return cursor()

    def _abs(self, x, y):
        l, t, r, b = self.bounds()
        nx = int((x - l) * 65535 / max(1, r - l - 1))
        ny = int((y - t) * 65535 / max(1, b - t - 1))
        _send(_mouse(M_MOVE | M_ABS | M_VDESK, nx, ny))

    def warp(self, x, y):
        user32.SetCursorPos(int(x), int(y))
        self._abs(x, y)

    def warp_display(self, disp, x, y):
        w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)   # 주 모니터
        self._abs(x * (w - 1), y * (h - 1))

    def move(self, dx, dy, dragging):
        x, y = cursor()
        l, t, r, b = self.bounds()
        self._abs(max(l, min(r - 1, x + dx)), max(t, min(b - 1, y + dy)))

    def button(self, btn, down):
        f = {1: (M_LDOWN, M_LUP), 2: (M_RDOWN, M_RUP), 3: (M_MDOWN, M_MUP)}.get(btn)
        if f:
            (self.btns.add if down else self.btns.discard)(btn)
            _send(_mouse(f[0] if down else f[1]))

    def scroll(self, dx, dy):
        # 맥 픽셀 스크롤 → 윈도우 휠 (40픽셀 ≈ 한 칸 120)
        if dy:
            _send(_mouse(M_WHEEL, data=int(dy * 3)))
        if dx:
            _send(_mouse(M_HWHEEL, data=int(-dx * 3)))

    def key(self, code, down, flags):
        vk = MAC_TO_VK.get(code)
        if vk:
            _send(_key(vk, not down))

    def toggle_hangul(self):
        _send(_key(0x15, False), _key(0x15, True))


# ── 커서 숨기기: 시스템 커서를 투명한 것으로 잠시 바꿈 ──
OCR = [32512, 32513, 32514, 32515, 32516, 32642, 32643, 32644, 32645, 32646, 32648, 32649, 32650]


def hide_cursor(hide):
    try:
        if hide:
            andm = (ctypes.c_ubyte * 128)(*([0xFF] * 128))
            xorm = (ctypes.c_ubyte * 128)(*([0] * 128))
            for o in OCR:
                c = user32.CreateCursor(None, 0, 0, 32, 32, andm, xorm)
                user32.SetSystemCursor(c, o)
        else:
            user32.SystemParametersInfoW(0x57, 0, None, 0)   # SPI_SETCURSORS: 원래 커서로
    except Exception:
        pass


WM = {0x200: "move", 0x201: (1, True), 0x202: (1, False), 0x204: (2, True), 0x205: (2, False),
      0x207: (3, True), 0x208: (3, False), 0x20A: "wheel", 0x20E: "hwheel"}
MOD_VK = {0xA0: F_SHIFT, 0xA1: F_SHIFT, 0x10: F_SHIFT, 0xA2: F_CMD, 0xA3: F_CMD, 0x11: F_CMD,
          0xA4: F_OPT, 0xA5: F_OPT, 0x12: F_OPT, 0x5B: F_CTRL, 0x5C: F_CTRL}


class WinCapture:
    """이 컴퓨터의 입력을 가로채서 Controller 로 넘김"""

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self.ok = False
        self.flags = 0
        self._last = cursor()
        self._mproc = HOOKPROC(self._mouse)
        self._kproc = HOOKPROC(self._kbd)

    def _mouse(self, n, wp, lp):
        try:
            if n == 0:
                m = ctypes.cast(lp, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if m.dwExtraInfo == MAGIC:
                    return user32.CallNextHookEx(None, n, wp, lp)
                kind = WM.get(wp)
                c = self.ctrl
                if kind == "move":
                    x, y = m.pt.x, m.pt.y
                    if c.remote:
                        cx, cy = cursor()       # 막아 둔 커서 위치와의 차이 = 움직임
                        if c.mouse_moved(x, y, x - cx, y - cy, vscreen()):
                            return 1
                    else:
                        lx, ly = self._last
                        dx, dy = x - lx, y - ly
                        l, t, r, b = vscreen()
                        # 화면 끝에 닿아 있는데 계속 미는 중이면 그쪽으로 움직인 것으로 봄
                        if x >= r - 1 and dx == 0 and abs(dy) <= 6: dx = 1
                        if x <= l and dx == 0 and abs(dy) <= 6: dx = -1
                        if y <= t and dy == 0 and abs(dx) <= 6: dy = -1
                        if y >= b - 1 and dy == 0 and abs(dx) <= 6: dy = 1
                        self._last = (x, y)
                        if c.mouse_moved(x, y, dx, dy, (l, t, r, b)):
                            return 1
                elif kind in ("wheel", "hwheel"):
                    d = ctypes.c_short(m.mouseData >> 16).value
                    if kind == "wheel":
                        if c.scroll(0, d / 3):
                            return 1
                    elif c.scroll(-d / 3, 0):
                        return 1
                elif isinstance(kind, tuple):
                    if c.mouse_button(*kind):
                        return 1
        except Exception as e:
            print("[마우스 처리 오류]", e)
        return user32.CallNextHookEx(None, n, wp, lp)

    def _kbd(self, n, wp, lp):
        try:
            if n == 0:
                k = ctypes.cast(lp, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if k.dwExtraInfo == MAGIC:
                    return user32.CallNextHookEx(None, n, wp, lp)
                down = wp in (0x100, 0x104)
                vk = k.vkCode
                code = VK_TO_MAC.get(vk)
                c = self.ctrl
                if vk in MOD_VK:
                    bit = MOD_VK[vk]
                    self.flags = (self.flags | bit) if down else (self.flags & ~bit)
                    if code is not None and c.flags_changed(code, self.flags):
                        return 1
                    return user32.CallNextHookEx(None, n, wp, lp)
                if vk in (0x14, 0x15):          # CapsLock / 한영
                    if c.remote:
                        if down:
                            c.flags_changed(57, self.flags)
                        return 1
                    return user32.CallNextHookEx(None, n, wp, lp)
                if code is not None and c.key(code, down, self.flags):
                    return 1
        except Exception as e:
            print("[키보드 처리 오류]", e)
        return user32.CallNextHookEx(None, n, wp, lp)

    def start(self):
        ready = threading.Event()

        def run():
            h1 = user32.SetWindowsHookExW(14, self._mproc, None, 0)
            h2 = user32.SetWindowsHookExW(13, self._kproc, None, 0)
            self.ok = bool(h1 and h2)
            ready.set()
            msg = W.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

        threading.Thread(target=run, daemon=True, name="hooks").start()
        ready.wait(5)
        return self.ok


class WinPlatform(BasePlatform):
    os = "windows"

    def __init__(self):
        super().__init__()
        self.injector = WinInjector()
        self.capture = None
        self._seq = -1
        self._clip = None

    def start_capture(self, ctrl):
        self.capture = WinCapture(ctrl)
        return self.capture.start()

    def on_enter(self, along):
        hide_cursor(True)

    def on_exit(self, side, along):
        hide_cursor(False)
        if along is None or not side:
            return
        l, t, r, b = vscreen()
        pt = {"right": (r - 4, t + along * (b - t)), "left": (l + 3, t + along * (b - t)),
              "top": (l + along * (r - l), t + 3), "bottom": (l + along * (r - l), b - 4)}[side]
        user32.SetCursorPos(int(pt[0]), int(pt[1]))
        if self.capture:
            self.capture._last = (int(pt[0]), int(pt[1]))

    def screen_size(self):
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    # ── 클립보드 (글자) ──
    def clip_get(self):
        seq = user32.GetClipboardSequenceNumber()
        if seq == self._seq:
            return self._clip
        self._seq = seq
        if not user32.OpenClipboard(None):
            return self._clip
        try:
            user32.GetClipboardData.restype = ctypes.c_void_p
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            h = user32.GetClipboardData(13)
            if not h:
                self._clip = None
                return None
            p = kernel32.GlobalLock(h)
            try:
                self._clip = ctypes.wstring_at(p)
            finally:
                kernel32.GlobalUnlock(h)
            return self._clip
        finally:
            user32.CloseClipboard()

    def clip_set(self, text):
        data = (text + "\0").encode("utf-16-le")
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [W.UINT, ctypes.c_void_p]
        for _ in range(5):
            if user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            return
        try:
            user32.EmptyClipboard()
            h = kernel32.GlobalAlloc(0x2, len(data))
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, data, len(data))
            kernel32.GlobalUnlock(h)
            user32.SetClipboardData(13, h)
        finally:
            user32.CloseClipboard()
        self._seq = user32.GetClipboardSequenceNumber()
        self._clip = text

    def notify(self, title, text):
        try:
            from winotify import Notification
            Notification(app_id="Continuity", title=title or "Continuity", msg=(text or "")[:250]).show()
        except Exception:
            pass

    def open_url(self, url):
        os.startfile(url)  # noqa  (기본 브라우저)

    def permissions(self):
        return {"input": bool(self.capture and self.capture.ok), "screen": True}

    def open_permission(self, kind):
        pass

    def _monitor_for(self, display, mons):
        return mons[1] if len(mons) > 1 else mons[0]
