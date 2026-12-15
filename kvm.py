"""키보드·마우스 공유 핵심 로직 (맥·윈도우 공통, 플랫폼 코드 없음 → 리눅스에서도 시험 가능).

Controller: 이 컴퓨터의 입력을 가로채 옆 기기로 보냄 (화면 끝·단축키로 전환)
Receiver:   다른 기기에서 온 입력을 이 컴퓨터에서 재현
"""
import threading
import time

from proto import (ENTRY_FOR_SIDE, F_CMD, F_CTRL, F_OPT, HANGUL_KEYS, MOD_MASK, P_ABS, P_BTN, P_ENTER,
                   P_KEY, P_LEAVE, P_MOVE, P_PING, P_RELEASE_ALL, P_SCROLL, pk_btn, pk_enter, pk_key,
                   pk_move, pk_scroll, pk_simple)

HOTKEY_K = 40
HOTKEY_L = 37   # Control+Option+L = 보던 페이지 폰에서 열기
NUM_KEYS = {18: 1, 19: 2, 20: 3, 21: 4}   # 1~4 (맥 키코드)
SIDES = ("right", "left", "top", "bottom")


def is_hotkey_mods(flags):
    # 맥: Control+Option / 윈도우: Ctrl+Alt (윈도우 Ctrl은 ⌘로 바뀌어 옴)
    return (flags & (F_CTRL | F_OPT)) == (F_CTRL | F_OPT) or (flags & (F_CMD | F_OPT)) == (F_CMD | F_OPT)


class Controller:
    def __init__(self, layout=None):
        self.lock = threading.Lock()
        self.layout = dict(layout or {})     # side → peer id
        self.ready = set()                   # 연결·인증이 끝난 기기 id
        self.remote = None                   # 지금 입력을 보내는 기기 id
        self.enabled = True
        self.queue = []
        self.buttons = set()
        self.on_enter = None                 # (peer, along)
        self.on_exit = None                  # (along or None)
        self.on_wake = None
        self.on_switch = None                # 상태 바뀜 알림
        self.on_handoff = None               # Control+Option+L

    # ── 큐 ──
    def _push(self, pkt):
        with self.lock:
            self.queue.append(pkt)
        if self.on_wake:
            self.on_wake()

    def _merge(self, kind, dx, dy):
        with self.lock:
            if self.queue and isinstance(self.queue[-1], list) and self.queue[-1][0] == kind:
                self.queue[-1][1] += dx
                self.queue[-1][2] += dy
            else:
                self.queue.append([kind, dx, dy])
        if self.on_wake:
            self.on_wake()

    def drain(self):
        with self.lock:
            q, self.queue = self.queue, []
        out = []
        for p in q:
            if isinstance(p, list):
                out.append(pk_move(p[1], p[2]) if p[0] == "m" else pk_scroll(p[1], p[2]))
            else:
                out.append(p)
        return b"".join(out)

    # ── 전환 ──
    def side_of(self, peer):
        for s, p in self.layout.items():
            if p == peer:
                return s
        return None

    def enter(self, peer, along=0.5):
        if not self.enabled or peer not in self.ready:
            return False
        if self.remote == peer:
            return True
        if self.remote:
            self.exit(None)
        side = self.side_of(peer) or "right"
        with self.lock:
            self.queue = []
        self.remote = peer
        self._push(pk_enter(ENTRY_FOR_SIDE[side], along))
        if self.on_enter:
            self.on_enter(peer, along)
        if self.on_switch:
            self.on_switch()
        return True

    def exit(self, along=None, tell=True):
        if not self.remote:
            return
        if tell:
            self._push(pk_simple(P_RELEASE_ALL))
            self._push(pk_simple(P_LEAVE))
        peer = self.remote
        self.remote = None
        if self.on_exit:
            self.on_exit(peer, along)
        if self.on_switch:
            self.on_switch()

    def cycle(self):
        order = [self.layout[s] for s in SIDES if self.layout.get(s) in self.ready]
        if not order:
            return
        if self.remote is None:
            self.enter(order[0])
        else:
            i = order.index(self.remote) if self.remote in order else -1
            if i + 1 < len(order):
                self.enter(order[i + 1])
            else:
                self.exit()

    def jump(self, n):
        """Control+Option+1 = 이 컴퓨터, 2·3·4 = 배치된 기기 순서대로"""
        order = [self.layout[s] for s in SIDES if self.layout.get(s) in self.ready]
        if n == 1:
            self.exit()
        elif 0 <= n - 2 < len(order):
            self.enter(order[n - 2])

    def peer_left(self, peer, along):
        if self.remote == peer:
            self.exit(along, tell=False)

    def peer_gone(self, peer):
        self.ready.discard(peer)
        if self.remote == peer:
            self.exit(None, tell=False)

    # ── 이 컴퓨터의 입력 (True = 이 컴퓨터에서는 막음) ──
    def mouse_moved(self, x, y, dx, dy, bounds):
        if self.remote:
            if dx or dy:
                self._merge("m", dx, dy)
            return True
        if not self.enabled or self.buttons:
            return False
        l, t, r, b = bounds
        hit = None
        if x >= r - 1 and dx > 0:
            hit = ("right", (y - t) / max(1, b - t))
        elif x <= l and dx < 0:
            hit = ("left", (y - t) / max(1, b - t))
        elif y <= t and dy < 0:
            hit = ("top", (x - l) / max(1, r - l))
        elif y >= b - 1 and dy > 0:
            hit = ("bottom", (x - l) / max(1, r - l))
        if hit:
            peer = self.layout.get(hit[0])
            if peer in self.ready:
                self.enter(peer, min(1.0, max(0.0, hit[1])))
                return True
        return False

    def mouse_button(self, btn, down):
        if self.remote:
            self._push(pk_btn(btn, down))
            return True
        (self.buttons.add if down else self.buttons.discard)(btn)
        return False

    def scroll(self, dx, dy):
        if self.remote:
            if dx or dy:
                self._merge("s", dx, dy)
            return True
        return False

    def key(self, code, down, flags):
        if is_hotkey_mods(flags) and code == HOTKEY_L:
            if down and self.on_handoff:
                self.on_handoff()
            return True
        if is_hotkey_mods(flags) and (code == HOTKEY_K or code in NUM_KEYS):
            if down:
                if code == HOTKEY_K:
                    self.cycle()
                else:
                    self.jump(NUM_KEYS[code])
            return True
        if self.remote:
            self._push(pk_key(code, down, flags))
            return True
        return False

    def flags_changed(self, code, flags):
        if not self.remote:
            return False
        if code == 57:
            self._push(pk_key(code, True, flags))
            self._push(pk_key(code, False, flags))
        elif code in MOD_MASK:
            self._push(pk_key(code, bool(flags & MOD_MASK[code]), flags))
        return True

    def ping(self):
        if self.remote:
            self._push(pk_simple(P_PING))


class Receiver:
    """다른 기기가 보낸 입력을 이 컴퓨터에서 재현. inj = 플랫폼 입력기(Injector)."""

    def __init__(self, inj, send_left):
        self.inj = inj
        self.send_left = send_left            # (edge, along) → 보낸 기기에 '돌아감' 알림
        self.active = False
        self.entry = None
        self.keys = set()
        self.flags = 0
        self.down_btns = set()
        self.last_rx = 0.0

    def release(self):
        for k in list(self.keys):
            try:
                self.inj.key(k, False, 0)
            except Exception:
                pass
        self.keys.clear()
        for b in list(self.down_btns):
            try:
                self.inj.button(b, False)
            except Exception:
                pass
        self.down_btns.clear()
        self.flags = 0

    def handle(self, p):
        self.last_rx = time.monotonic()
        t = p[0]
        if t == P_PING:
            return
        if t == P_ENTER:
            _, edge, along = p
            l, tp, r, b = self.inj.bounds()
            if edge in (0, 1):
                x = (l + 2) if edge == 0 else (r - 3)
                y = tp + along * (b - tp)
            else:
                y = (tp + 2) if edge == 2 else (b - 3)
                x = l + along * (r - l)
            self.inj.warp(x, y)
            self.entry, self.active = edge, True
            return
        if t == P_LEAVE:
            self.release()
            self.active = False
            return
        if t == P_RELEASE_ALL:
            self.release()
            return
        if t == P_ABS:
            _, x, y, disp = p
            self.inj.warp_display(disp, x, y)
            return
        if t == P_MOVE:
            _, dx, dy = p
            if self.active and not self.down_btns:
                x, y = self.inj.pos()
                l, tp, r, b = self.inj.bounds()
                e = self.entry
                out = ((e == 0 and x <= l + 1 and dx < 0) or (e == 1 and x >= r - 2 and dx > 0) or
                       (e == 2 and y <= tp + 1 and dy < 0) or (e == 3 and y >= b - 2 and dy > 0))
                if out:
                    along = (y - tp) / max(1, b - tp) if e in (0, 1) else (x - l) / max(1, r - l)
                    self.release()
                    self.active = False
                    self.send_left(e, max(0.0, min(1.0, along)))
                    return
            self.inj.move(dx, dy, bool(self.down_btns))
            return
        if t == P_BTN:
            _, btn, down = p
            (self.down_btns.add if down else self.down_btns.discard)(btn)
            self.inj.button(btn, down)
            return
        if t == P_SCROLL:
            _, dx, dy = p
            self.inj.scroll(dx, dy)
            return
        if t == P_KEY:
            _, code, down, flags = p
            if code in MOD_MASK:
                bit = MOD_MASK[code]
                self.flags = (self.flags | bit) if down else (self.flags & ~bit)
            if code in HANGUL_KEYS:
                if down:
                    self.inj.toggle_hangul()
                return
            if code == 54 and getattr(self.inj, "right_cmd_hangul", True):
                # 오른쪽 ⌘ 단독 → 한/영
                if down:
                    self._rcmd = True
                elif getattr(self, "_rcmd", False):
                    self._rcmd = False
                    self.inj.toggle_hangul()
                return
            if down:
                self._rcmd = False
            (self.keys.add if down else self.keys.discard)(code)
            self.inj.key(code, down, self.flags)
