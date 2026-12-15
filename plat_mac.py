"""맥 전용: 입력 가로채기·재현(Quartz), 커서 숨기기, 한/영 전환, 클립보드, 가상 화면, 화면 캡처, 알림."""
import ctypes
import subprocess
import threading
import time

import Quartz as Q

from plat_base import BasePlatform, Injector
from proto import F_CAPS, MOD_MASK

MAGIC = 0x0C0471  # 우리가 만든 입력 표시 (내 이벤트 탭이 다시 가로채지 않게)

# ── CoreFoundation / Carbon (ctypes) ──
_cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_cf.CFRelease.argtypes = [ctypes.c_void_p]
_cf.CFArrayGetCount.restype = ctypes.c_long
_cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
_cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
_cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
_cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
_cf.CFStringCreateWithCString.restype = ctypes.c_void_p
_cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
_cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
_cf.CFBooleanGetValue.restype = ctypes.c_bool
try:
    _carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
    _carbon.TISCopyCurrentKeyboardInputSource.restype = ctypes.c_void_p
    _carbon.TISCreateInputSourceList.restype = ctypes.c_void_p
    _carbon.TISCreateInputSourceList.argtypes = [ctypes.c_void_p, ctypes.c_bool]
    _carbon.TISGetInputSourceProperty.restype = ctypes.c_void_p
    _carbon.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    _carbon.TISSelectInputSource.argtypes = [ctypes.c_void_p]
    _kID = ctypes.c_void_p.in_dll(_carbon, "kTISPropertyInputSourceID")
    _kSel = ctypes.c_void_p.in_dll(_carbon, "kTISPropertyInputSourceIsSelectCapable")
    _kCat = ctypes.c_void_p.in_dll(_carbon, "kTISPropertyInputSourceCategory")
except Exception:
    _carbon = None


def _cfstr(ref):
    if not ref:
        return ""
    buf = ctypes.create_string_buffer(512)
    _cf.CFStringGetCString(ref, buf, 512, 0x08000100)
    return buf.value.decode(errors="ignore")


def _src_id(src):
    return _cfstr(_carbon.TISGetInputSourceProperty(src, _kID)) if src else ""


def _on_main(fn):
    try:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(fn)
    except Exception:
        fn()


def toggle_input_source():
    """한글 ↔ 영문 입력 소스 바꾸기"""
    if not _carbon:
        return

    def do():
        cur = _carbon.TISCopyCurrentKeyboardInputSource()
        cur_id = _src_id(cur)
        if cur:
            _cf.CFRelease(cur)
        lst = _carbon.TISCreateInputSourceList(None, False)
        if not lst:
            return
        cands = []
        for i in range(_cf.CFArrayGetCount(lst)):
            s = _cf.CFArrayGetValueAtIndex(lst, i)
            sel = _carbon.TISGetInputSourceProperty(s, _kSel)
            cat = _cfstr(_carbon.TISGetInputSourceProperty(s, _kCat))
            if sel and _cf.CFBooleanGetValue(sel) and "Keyboard" in cat:
                cands.append((s, _src_id(s)))
        is_ko = "Korean" in cur_id
        pick = None
        for s, sid in cands:
            if is_ko and "Korean" not in sid and sid != cur_id:
                pick = s if pick is None or "ABC" in sid or "US" in sid else pick
            elif not is_ko and "Korean" in sid:
                pick = pick or s
        if pick:
            _carbon.TISSelectInputSource(pick)
        _cf.CFRelease(lst)
    _on_main(do)


# ── 커서 숨기기 (다른 앱이 앞에 있어도) ──
_cursor_bg = False


def _allow_background_cursor():
    global _cursor_bg
    try:
        lib = None
        for path in ("/System/Library/PrivateFrameworks/SkyLight.framework/SkyLight",
                     "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"):
            try:
                l = ctypes.cdll.LoadLibrary(path)
                l._CGSDefaultConnection
                lib = l
                break
            except Exception:
                continue
        if not lib:
            return
        lib._CGSDefaultConnection.restype = ctypes.c_int
        lib.CGSSetConnectionProperty.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
        key = _cf.CFStringCreateWithCString(None, b"SetsCursorInBackground", 0x08000100)
        val = ctypes.c_void_p.in_dll(_cf, "kCFBooleanTrue")
        conn = lib._CGSDefaultConnection()
        lib.CGSSetConnectionProperty(conn, conn, key, val)
        _cursor_bg = True
    except Exception:
        pass


def displays():
    err, ids, n = Q.CGGetActiveDisplayList(16, None, None)
    return list(ids or [])[:n]


def union_bounds():
    l = t = 1e9
    r = b = -1e9
    for d in displays():
        rc = Q.CGDisplayBounds(d)
        l = min(l, rc.origin.x); t = min(t, rc.origin.y)
        r = max(r, rc.origin.x + rc.size.width); b = max(b, rc.origin.y + rc.size.height)
    if l > r:
        rc = Q.CGDisplayBounds(Q.CGMainDisplayID())
        return rc.origin.x, rc.origin.y, rc.origin.x + rc.size.width, rc.origin.y + rc.size.height
    return l, t, r, b


def _post(ev):
    Q.CGEventSetIntegerValueField(ev, Q.kCGEventSourceUserData, MAGIC)
    Q.CGEventPost(Q.kCGHIDEventTap, ev)


class MacInjector(Injector):
    def __init__(self):
        self.btns = set()
        self._last_click = (0, 0, 0.0)
        self._flags = 0
        self._b = union_bounds()
        self._bt = 0

    def bounds(self):
        now = time.monotonic()
        if now - self._bt > 2:
            self._b, self._bt = union_bounds(), now
        return self._b

    def pos(self):
        p = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return p.x, p.y

    def _moved(self, x, y, dx=0, dy=0):
        if 1 in self.btns:
            t, b = Q.kCGEventLeftMouseDragged, Q.kCGMouseButtonLeft
        elif 2 in self.btns:
            t, b = Q.kCGEventRightMouseDragged, Q.kCGMouseButtonRight
        elif 3 in self.btns:
            t, b = Q.kCGEventOtherMouseDragged, Q.kCGMouseButtonCenter
        else:
            t, b = Q.kCGEventMouseMoved, Q.kCGMouseButtonLeft
        ev = Q.CGEventCreateMouseEvent(None, t, (x, y), b)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaX, int(dx))
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaY, int(dy))
        _post(ev)

    def warp(self, x, y):
        Q.CGWarpMouseCursorPosition((x, y))
        Q.CGAssociateMouseAndMouseCursorPosition(True)
        self._moved(x, y)

    def warp_display(self, disp, x, y):
        d = disp or Q.CGMainDisplayID()
        rc = Q.CGDisplayBounds(d)
        if rc.size.width <= 0:
            rc = Q.CGDisplayBounds(Q.CGMainDisplayID())
        px = rc.origin.x + x * (rc.size.width - 1)
        py = rc.origin.y + y * (rc.size.height - 1)
        self._moved(px, py)

    def move(self, dx, dy, dragging):
        x, y = self.pos()
        l, t, r, b = self.bounds()
        nx = max(l, min(r - 1, x + dx))
        ny = max(t, min(b - 1, y + dy))
        self._moved(nx, ny, dx, dy)

    def button(self, btn, down):
        x, y = self.pos()
        kinds = {1: (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft),
                 2: (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight),
                 3: (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGMouseButtonCenter)}
        if btn not in kinds:
            return
        dn, up, b = kinds[btn]
        (self.btns.add if down else self.btns.discard)(btn)
        ev = Q.CGEventCreateMouseEvent(None, dn if down else up, (x, y), b)
        # 두 번 클릭 판단
        lb, n, lt = self._last_click
        now = time.monotonic()
        if down:
            n = n + 1 if (lb == btn and now - lt < 0.4) else 1
            self._last_click = (btn, n, now)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, max(1, self._last_click[1]))
        if self._flags:
            Q.CGEventSetFlags(ev, self._flags)
        _post(ev)

    def scroll(self, dx, dy):
        ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitPixel, 2, int(dy), int(dx))
        _post(ev)

    def key(self, code, down, flags):
        mods = 0
        for c, bit in ((56, Q.kCGEventFlagMaskShift), (60, Q.kCGEventFlagMaskShift), (59, Q.kCGEventFlagMaskControl),
                       (62, Q.kCGEventFlagMaskControl), (58, Q.kCGEventFlagMaskAlternate),
                       (61, Q.kCGEventFlagMaskAlternate), (55, Q.kCGEventFlagMaskCommand),
                       (54, Q.kCGEventFlagMaskCommand)):
            if flags & MOD_MASK.get(c, 0):
                mods |= bit
        self._flags = mods
        ev = Q.CGEventCreateKeyboardEvent(None, int(code), bool(down))
        Q.CGEventSetFlags(ev, mods)
        _post(ev)

    def toggle_hangul(self):
        toggle_input_source()


BTN = {Q.kCGEventLeftMouseDown: (1, True), Q.kCGEventLeftMouseUp: (1, False),
       Q.kCGEventRightMouseDown: (2, True), Q.kCGEventRightMouseUp: (2, False),
       Q.kCGEventOtherMouseDown: (3, True), Q.kCGEventOtherMouseUp: (3, False)}
MOVES = (Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged)


class MacCapture:
    """이 맥의 입력을 가로채서 Controller 로 넘김 ('손쉬운 사용' 권한 필요)"""

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self.tap = None
        self.ok = False
        self._b = union_bounds()
        self._n = 0

    def bounds(self):
        self._n += 1
        if self._n % 300 == 0:
            self._b = union_bounds()
        return self._b

    def _cb(self, proxy, etype, ev, refcon):
        try:
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                if self.tap:
                    Q.CGEventTapEnable(self.tap, True)
                return ev
            if Q.CGEventGetIntegerValueField(ev, Q.kCGEventSourceUserData) == MAGIC:
                return ev
            c = self.ctrl
            if etype in MOVES:
                loc = Q.CGEventGetLocation(ev)
                dx = Q.CGEventGetIntegerValueField(ev, Q.kCGMouseEventDeltaX)
                dy = Q.CGEventGetIntegerValueField(ev, Q.kCGMouseEventDeltaY)
                return None if c.mouse_moved(loc.x, loc.y, dx, dy, self.bounds()) else ev
            if etype in BTN:
                return None if c.mouse_button(*BTN[etype]) else ev
            if etype == Q.kCGEventScrollWheel:
                if not c.remote:
                    return ev
                if Q.CGEventGetIntegerValueField(ev, getattr(Q, "kCGScrollWheelEventMomentumPhase", 123)):
                    return None   # 손 뗀 뒤 관성 스크롤은 안 보냄
                if Q.CGEventGetIntegerValueField(ev, Q.kCGScrollWheelEventIsContinuous):
                    dy = Q.CGEventGetIntegerValueField(ev, Q.kCGScrollWheelEventPointDeltaAxis1)
                    dx = Q.CGEventGetIntegerValueField(ev, Q.kCGScrollWheelEventPointDeltaAxis2)
                else:
                    dy = Q.CGEventGetIntegerValueField(ev, Q.kCGScrollWheelEventDeltaAxis1) * 40
                    dx = Q.CGEventGetIntegerValueField(ev, Q.kCGScrollWheelEventDeltaAxis2) * 40
                return None if c.scroll(dx, dy) else ev
            if etype in (Q.kCGEventKeyDown, Q.kCGEventKeyUp):
                code = Q.CGEventGetIntegerValueField(ev, Q.kCGKeyboardEventKeycode)
                return None if c.key(code, etype == Q.kCGEventKeyDown, Q.CGEventGetFlags(ev)) else ev
            if etype == Q.kCGEventFlagsChanged:
                code = Q.CGEventGetIntegerValueField(ev, Q.kCGKeyboardEventKeycode)
                return None if c.flags_changed(code, Q.CGEventGetFlags(ev)) else ev
        except Exception as e:
            print("[입력 처리 오류]", e)
        return ev

    def start(self):
        ready = threading.Event()

        def run():
            mask = 0
            for t in list(MOVES) + list(BTN) + [Q.kCGEventScrollWheel, Q.kCGEventKeyDown, Q.kCGEventKeyUp,
                                                Q.kCGEventFlagsChanged]:
                mask |= Q.CGEventMaskBit(t)
            self.tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap,
                                          Q.kCGEventTapOptionDefault, mask, self._cb, None)
            if not self.tap:
                ready.set()
                return
            src = Q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
            Q.CFRunLoopAddSource(Q.CFRunLoopGetCurrent(), src, Q.kCFRunLoopCommonModes)
            Q.CGEventTapEnable(self.tap, True)
            self.ok = True
            ready.set()
            Q.CFRunLoopRun()

        threading.Thread(target=run, daemon=True, name="eventtap").start()
        ready.wait(5)
        return self.ok


class MacPlatform(BasePlatform):
    os = "mac"

    def __init__(self):
        super().__init__()
        _allow_background_cursor()
        self.injector = MacInjector()
        self.capture = None
        self._hidden = False
        self._saved_src = None
        self._vds = {}
        try:
            import objc
            objc.lookUpClass("CGVirtualDisplay")
            self.can_virtual_display = True
        except Exception:
            self.can_virtual_display = False
        from AppKit import NSPasteboard
        self._pb = NSPasteboard.generalPasteboard()
        self._pb_count = -1
        self._pb_text = None

    def start_capture(self, ctrl):
        self.capture = MacCapture(ctrl)
        return self.capture.start()

    # ── 다른 기기를 조작하기 시작/끝: 커서 고정·숨김, 입력 소스 기억·복원 ──
    def on_enter(self, along):
        Q.CGAssociateMouseAndMouseCursorPosition(False)
        if _carbon:
            try:
                if self._saved_src:
                    _cf.CFRelease(self._saved_src)
                self._saved_src = _carbon.TISCopyCurrentKeyboardInputSource()
            except Exception:
                self._saved_src = None
        self._cursor(True)

    def on_exit(self, side, along):
        Q.CGAssociateMouseAndMouseCursorPosition(True)
        self._cursor(False)
        src, self._saved_src = self._saved_src, None
        if _carbon and src:
            def do():
                _carbon.TISSelectInputSource(src)
                _cf.CFRelease(src)
            _on_main(do)
        if along is None or not side:
            return
        l, t, r, b = union_bounds()
        pt = {"right": (r - 4, t + along * (b - t)), "left": (l + 3, t + along * (b - t)),
              "top": (l + along * (r - l), t + 3), "bottom": (l + along * (r - l), b - 4)}[side]
        Q.CGWarpMouseCursorPosition(pt)
        Q.CGAssociateMouseAndMouseCursorPosition(True)

    def _cursor(self, hide):
        if hide == self._hidden:
            return
        self._hidden = hide

        def do():
            (Q.CGDisplayHideCursor if hide else Q.CGDisplayShowCursor)(Q.CGMainDisplayID())
        do() if _cursor_bg else _on_main(do)

    def screen_size(self):
        rc = Q.CGDisplayBounds(Q.CGMainDisplayID())
        return int(rc.size.width), int(rc.size.height)

    def clip_get(self):
        n = self._pb.changeCount()
        if n != self._pb_count:
            self._pb_count = n
            from AppKit import NSPasteboardTypeString
            self._pb_text = self._pb.stringForType_(NSPasteboardTypeString)
        return self._pb_text

    def clip_set(self, text):
        from AppKit import NSPasteboardTypeString
        self._pb.clearContents()
        self._pb.setString_forType_(text, NSPasteboardTypeString)
        self._pb_count = self._pb.changeCount()
        self._pb_text = text

    def notify(self, title, text):
        def esc(s):
            return (s or "").replace("\\", "\\\\").replace('"', '\\"')[:300]
        subprocess.Popen(["osascript", "-e", f'display notification "{esc(text)}" with title "{esc(title)}"'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ── 보던 웹 페이지 주소 (크롬·사파리·엣지·웨일) ──
    BROWSERS = (
        ("com.google.Chrome", "Google Chrome", "chrome"),
        ("com.microsoft.edgemac", "Microsoft Edge", "chrome"),
        ("com.naver.Whale", "Whale", "chrome"),
        ("com.apple.Safari", "Safari", "safari"),
    )

    def _url_from(self, app, kind):
        if kind == "chrome":
            script = (f'tell application "{app}"\n'
                      '  repeat with w in windows\n'
                      '    set u to URL of active tab of w\n'
                      '    if u does not start with "http://127.0.0.1" and u does not start with "chrome" then return u\n'
                      '  end repeat\n'
                      'end tell\nreturn ""')
        else:
            script = f'tell application "{app}" to return URL of current tab of front window'
        try:
            r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=4)
            u = r.stdout.strip()
            return u if u.startswith(("http://", "https://")) and not u.startswith("http://127.0.0.1") else None
        except Exception:
            return None

    def current_url(self):
        try:
            from AppKit import NSWorkspace
            front = NSWorkspace.sharedWorkspace().frontmostApplication().bundleIdentifier()
            running = {a.bundleIdentifier() for a in NSWorkspace.sharedWorkspace().runningApplications()}
        except Exception:
            front, running = None, set()
        order = sorted(self.BROWSERS, key=lambda b: b[0] != front)   # 앞에 있는 브라우저 먼저
        for bid, app, kind in order:
            if running and bid not in running:
                continue
            u = self._url_from(app, kind)
            if u:
                return u
        return super().current_url()   # 못 찾으면 복사해 둔 주소

    def open_url(self, url):
        subprocess.Popen(["open", url])

    def permissions(self):
        out = {"input": bool(self.capture and self.capture.ok)}
        try:
            out["screen"] = bool(Q.CGPreflightScreenCaptureAccess())
        except Exception:
            out["screen"] = None
        return out

    def open_permission(self, kind):
        pane = {"accessibility": "Privacy_Accessibility", "screen": "Privacy_ScreenCapture",
                "network": "Privacy_LocalNetwork"}.get(kind, "Privacy_Accessibility")
        if kind == "screen":
            try:
                Q.CGRequestScreenCaptureAccess()
            except Exception:
                pass
        subprocess.Popen(["open", f"x-apple.systempreferences:com.apple.preference.security?{pane}"])

    def _monitor_for(self, display, mons):
        d = display or Q.CGMainDisplayID()
        rc = Q.CGDisplayBounds(d)
        for m in mons[1:]:
            if abs(m["left"] - rc.origin.x) < 2 and abs(m["top"] - rc.origin.y) < 2:
                return m
        return mons[1]

    # ── 가상 화면 (보조 모니터) ── macOS 내부 CGVirtualDisplay 사용
    def create_virtual_display(self, w, h):
        import objc
        Desc = objc.lookUpClass("CGVirtualDisplayDescriptor")
        Disp = objc.lookUpClass("CGVirtualDisplay")
        Sett = objc.lookUpClass("CGVirtualDisplaySettings")
        Mode = objc.lookUpClass("CGVirtualDisplayMode")
        result = {}
        done = threading.Event()

        def make():
            try:
                d = Desc.alloc().init()
                try:
                    from libdispatch import dispatch_get_main_queue
                    d.setQueue_(dispatch_get_main_queue())
                except Exception:
                    pass
                d.setName_("Continuity 보조 모니터")
                d.setMaxPixelsWide_(w * 2)
                d.setMaxPixelsHigh_(h * 2)
                d.setSizeInMillimeters_((w * 0.2646, h * 0.2646))
                d.setProductID_(0x1234)
                d.setVendorID_(0x3456)
                d.setSerialNum_(0x0001)
                disp = Disp.alloc().initWithDescriptor_(d)
                s = Sett.alloc().init()
                s.setHiDPI_(1)
                s.setModes_([Mode.alloc().initWithWidth_height_refreshRate_(w, h, 60.0)])
                disp.applySettings_(s)
                result["disp"] = disp
            except Exception as e:
                result["err"] = e
            done.set()
        _on_main(make)
        done.wait(10)
        if "disp" not in result:
            raise RuntimeError(f"가상 화면을 만들지 못했습니다: {result.get('err', '시간 초과')}")
        did = int(result["disp"].displayID())
        self._vds[did] = result["disp"]
        time.sleep(1.0)   # 시스템이 새 화면을 알아챌 시간
        return did

    def destroy_virtual_display(self, did):
        # 참조를 놓으면 macOS가 가상 화면을 없앰
        _on_main(lambda: self._vds.pop(did, None))


def run_menubar(url, node):
    """맥 메뉴 막대 아이콘(설정 열기·끄기)과 앱 다시 열기 처리. 메인 스레드에서 실행."""
    import objc
    from AppKit import NSApplication, NSImage, NSMenu, NSMenuItem, NSObject, NSStatusBar, NSVariableStatusItemLength
    from PyObjCTools import AppHelper
    from plat_base import browser_app_window

    class Delegate(NSObject):
        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, flag):
            browser_app_window(url)
            return True

        def openSettings_(self, sender):
            browser_app_window(url)

        def goHome_(self, sender):
            node.ctrl.exit()

        def handoff_(self, sender):
            node._hotkey_handoff()

        def scan_(self, sender):
            try:
                node.request_scan()
            except Exception as e:
                from plat_mac import MacPlatform  # noqa
                node.plat.notify("서류 스캔", str(e))

        def quit_(self, sender):
            node.shutdown()
            AppHelper.stopEventLoop()

        def tick_(self, timer):
            # 연결된 폰의 배터리를 메뉴 막대 아이콘 옆에 표시
            txt = ""
            for pid, p in node.cfg["peers"].items():
                if p.get("os") == "android" and pid in node.conns and p.get("battery", -1) >= 0:
                    txt = f" {p['battery']}%" + ("⚡" if p.get("charging") else "")
                    break
            item.button().setTitle_((base_title + txt) if (base_title or txt) else "")

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(1)   # 메뉴 막대 앱 (Dock 아이콘 없음)
    d = Delegate.alloc().init()
    app.setDelegate_(d)
    item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
    img = None
    try:
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("display.2", "Continuity")
    except Exception:
        pass
    base_title = ""
    if img:
        img.setTemplate_(True)
        item.button().setImage_(img)
    else:
        base_title = "⇄"
        item.button().setTitle_(base_title)
    menu = NSMenu.alloc().init()
    for title, sel in (("Continuity 설정 열기", "openSettings:"), ("이 맥으로 돌아오기", "goHome:"),
                       ("보던 페이지 폰에서 열기  (⌃⌥L)", "handoff:"), ("폴드7로 서류 스캔", "scan:"), (None, None),
                       ("Continuity 끄기", "quit:")):
        if title is None:
            menu.addItem_(NSMenuItem.separatorItem())
            continue
        mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, "")
        mi.setTarget_(d)
        menu.addItem_(mi)
    item.setMenu_(menu)
    from Foundation import NSTimer
    timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(5.0, d, "tick:", None, True)
    run_menubar._keep = (d, item, menu, timer)
    AppHelper.runEventLoop()
