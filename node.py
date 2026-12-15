"""Continuity 노드: 기기 찾기·짝짓기·연결 유지, 그리고 입력·클립보드·파일·화면·알림 주고받기."""
import asyncio
import json
import os
import random
import socket
import threading
import time
import uuid

import proto as P
from kvm import Controller, Receiver

CHUNK = 256 * 1024


def config_dir():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "Continuity")
    if os.uname().sysname == "Darwin":
        return os.path.expanduser("~/Library/Application Support/Continuity")
    return os.path.expanduser("~/.config/continuity")


def downloads_dir():
    d = os.path.join(os.path.expanduser("~"), "Downloads", "Continuity")
    os.makedirs(d, exist_ok=True)
    return d


DEFAULT_FEATURES = {"kvm": True, "clip": True, "files": True, "view": True, "monitor": True,
                    "notify": True, "hide_cursor": True, "right_cmd_hangul": True, "ble_fallback": True,
                    "autostart": False, "receive_only": False,
                    "accept_control": True}


class Conn:
    def __init__(self, node, reader, writer, outgoing):
        self.node, self.reader, self.writer, self.outgoing = node, reader, writer, outgoing
        self.peer = None            # 상대 id
        self.info = {}
        self.authed = False
        self.last_rx = time.monotonic()
        self.stream_task = None     # 내 화면을 이 상대에게 보내는 중
        self.files = {}             # 받는 중인 파일
        self.closed = False

    def send(self, t, payload=b""):
        if self.closed:
            return
        try:
            self.writer.write(P.frame(t, payload))
        except Exception:
            self.close()

    async def drain(self):
        try:
            await self.writer.drain()
        except Exception:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.close()
        except Exception:
            pass


class Node:
    def __init__(self, plat, cfg_path=None, port=P.PORT, advertise=True):
        self.plat = plat
        self.port = port
        self.advertise = advertise
        self.cfg_path = cfg_path or os.path.join(config_dir(), "config.json")
        self.cfg = self._load()
        self.loop = asyncio.new_event_loop()
        self.conns = {}             # peer id → Conn (인증된 것)
        self.ble = {}               # peer id → 블루투스 연결(폰)
        self.discovered = {}        # mDNS로 찾은 기기 id → {name, os, host}
        self.frames = {}            # peer id → (번호, jpeg)
        self.frame_cv = threading.Condition()
        self.view_alive = {}        # peer id → 마지막으로 화면 보기 창이 살아 있다고 알린 시각
        self.transfers = []         # 파일 주고받기 기록
        self.notifications = []
        self.log = []
        self.monitor = None         # {"peer", "display", "w", "h"}
        self.incoming_monitor = None
        self._clip_last = None
        self._clip_from_peer = None
        self.ctrl = Controller(self.cfg.get("layout"))
        self.ctrl.enabled = self.feat("kvm") and not self.feat("receive_only")
        self.ctrl.on_wake = self._wake_sender
        self.ctrl.on_handoff = self._hotkey_handoff
        self.ctrl.on_enter = lambda peer, along: plat.on_enter(along) if plat else None
        self.ctrl.on_exit = lambda peer, along: plat.on_exit(self._side_of(peer), along) if plat else None
        self.recv_from = None       # 지금 나를 조작하는 기기 id
        self.receiver = Receiver(plat.injector if plat else None, self._send_left) if plat else None
        if plat and plat.injector:
            plat.injector.right_cmd_hangul = self.feat("right_cmd_hangul")
        self._wake = None
        self._zc = None

    # ── 설정 ──
    def _load(self):
        try:
            with open(self.cfg_path, encoding="utf-8") as f:
                c = json.load(f)
        except Exception:
            c = {}
            if os.name == "nt":
                # 서피스(윈도우)를 처음 켜면: 조작받기만 (역할 메뉴에서 바꿀 수 있음)
                c["features"] = {"receive_only": True}
        c.setdefault("id", uuid.uuid4().hex[:12])
        c.setdefault("name", socket.gethostname().split(".")[0][:30] or "내 컴퓨터")
        c.setdefault("pin", f"{random.randint(100000, 999999)}")
        c.setdefault("peers", {})
        c.setdefault("layout", {})
        f = dict(DEFAULT_FEATURES)
        f.update(c.get("features", {}))
        c["features"] = f
        return c

    def save(self):
        os.makedirs(os.path.dirname(self.cfg_path), exist_ok=True)
        tmp = self.cfg_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(self.cfg, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, self.cfg_path)

    def feat(self, k):
        return bool(self.cfg["features"].get(k, DEFAULT_FEATURES.get(k, True)))

    def say(self, msg):
        self.log.append((time.strftime("%H:%M:%S"), msg))
        self.log = self.log[-60:]

    def _side_of(self, peer):
        return self.ctrl.side_of(peer)

    # ── 시작 ──
    def start(self):
        threading.Thread(target=self._run, daemon=True, name="node").start()
        threading.Thread(target=self._clip_loop, daemon=True, name="clip").start()
        if self.advertise:
            threading.Thread(target=self._mdns, daemon=True, name="mdns").start()

    def call(self, coro, timeout=30):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def soon(self, fn, *a):
        self.loop.call_soon_threadsafe(fn, *a)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self._wake = asyncio.Event()
        self.loop.run_until_complete(self._serve())
        self.loop.create_task(self._sender())
        self.loop.create_task(self._keeper())
        self.loop.run_forever()

    async def _serve(self):
        self.server = await asyncio.start_server(self._accept, "0.0.0.0", self.port)

    # ── 찾기 (mDNS / Bonjour) ──
    def _mdns(self):
        try:
            from zeroconf import ServiceBrowser, ServiceInfo, ServiceListener, Zeroconf
        except Exception as e:
            self.say(f"기기 찾기 기능을 켤 수 없습니다: {e}")
            return
        node = self

        class L(ServiceListener):
            def add_service(self, zc, t, name):
                info = zc.get_service_info(t, name, 2000)
                if not info:
                    return
                props = {k.decode(): (v or b"").decode(errors="ignore") for k, v in info.properties.items()}
                pid = props.get("id")
                addrs = [a for a in info.parsed_addresses() if ":" not in a]
                if not pid or pid == node.cfg["id"] or not addrs:
                    return
                node.discovered[pid] = {"name": props.get("name") or name.split(".")[0], "os": props.get("os", ""),
                                        "host": addrs[0], "port": info.port, "seen": time.time()}
                p = node.cfg["peers"].get(pid)
                if p and (p.get("host") != addrs[0] or p.get("port") != info.port):
                    p["host"], p["port"] = addrs[0], info.port
                    node.save()

            def update_service(self, zc, t, name):
                self.add_service(zc, t, name)

            def remove_service(self, zc, t, name):
                pass

        try:
            zc = Zeroconf()
            self._zc = zc
            ip = self._my_ip()
            info = ServiceInfo(P.SERVICE_TYPE, f"{self.cfg['name']}-{self.cfg['id'][:4]}.{P.SERVICE_TYPE}",
                               addresses=[socket.inet_aton(ip)], port=self.port,
                               properties={"id": self.cfg["id"], "name": self.cfg["name"],
                                           "os": self.plat.os if self.plat else "test", "v": str(P.VERSION)})
            zc.register_service(info)
            ServiceBrowser(zc, P.SERVICE_TYPE, L())
        except Exception as e:
            self.say(f"기기 찾기 오류: {e}")

    @staticmethod
    def _my_ip():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except Exception:
            return "127.0.0.1"
        finally:
            s.close()

    # ── 연결 ──
    def hello(self):
        scr = self.plat.screen_size() if self.plat else (1920, 1080)
        return {"id": self.cfg["id"], "name": self.cfg["name"], "os": self.plat.os if self.plat else "test",
                "screen": list(scr), "v": P.VERSION,
                "can": {"monitor_host": bool(self.plat and self.plat.can_virtual_display)},
                "role": self.my_role()}

    # ── 역할: 조작하기 / 조작받기 ──
    def my_role(self):
        return {"control": self.feat("kvm") and not self.feat("receive_only"),
                "receive": self.feat("accept_control"), "can_control": True}

    def set_my_role(self, control=None, receive=None, by=None):
        if control is not None:
            self.cfg["features"]["receive_only"] = not control
            if control:
                self.cfg["features"]["kvm"] = True
        if receive is not None:
            self.cfg["features"]["accept_control"] = bool(receive)
        r = self.my_role()
        self.ctrl.enabled = r["control"]
        if not r["control"]:
            self.ctrl.exit()
        elif self.plat and hasattr(self.plat, "start_capture") and not getattr(self, "_capture_on", False):
            try:
                self._capture_on = bool(self.plat.start_capture(self.ctrl))
            except Exception as e:
                self.say(f"키보드·마우스 가로채기 시작 실패: {e}")
        if not r["receive"] and self.receiver and self.recv_from:
            self.receiver.release()
            self._send_left(0, 0.5)
            self.recv_from = None
        self.save()
        who = f" ({by}에서 바꿈)" if by else ""
        self.say("역할: " + ("조작하기 켬" if r["control"] else "조작하기 끔") + " · "
                 + ("조작받기 켬" if r["receive"] else "조작받기 끔") + who)
        for c in list(self.conns.values()):
            c.send(P.T_ROLE_STATE, r)

    def set_role(self, peer, control=None, receive=None):
        """peer == 내 id 이면 이 컴퓨터, 아니면 연결된 기기에 바꾸라고 보냄."""
        if peer in (None, "", "me", self.cfg["id"]):
            self.set_my_role(control, receive)
            return True
        c = self.conns.get(peer)
        if not c:
            return False
        m = {}
        if control is not None:
            m["control"] = bool(control)
        if receive is not None:
            m["receive"] = bool(receive)
        c.send(P.T_ROLE, m)
        return True

    def _apply_peer_role(self, peer, r):
        p = self.cfg["peers"].setdefault(peer, {})
        phone = p.get("os") == "android"
        p["role"] = {"control": False if phone else bool(r.get("control", True)),
                     "receive": bool(r.get("receive", True)),
                     "can_control": False if phone else bool(r.get("can_control", True))}
        if p["role"]["receive"]:
            if peer in self.conns or peer in self.ble:
                self.ctrl.ready.add(peer)
        else:
            self.ctrl.peer_gone(peer)

    async def connect(self, host, port, pin, peer_hint=None):
        """다른 기기에 연결하고 PIN 확인. 성공하면 상대 id."""
        r, w = await asyncio.wait_for(asyncio.open_connection(host, port), 6)
        sock = w.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        c = Conn(self, r, w, outgoing=True)
        body = self.hello()
        body["pin"] = pin
        c.send(P.T_AUTH, body)
        await c.drain()
        t, data = await asyncio.wait_for(P.read_frame(r), 8)
        if t != P.T_AUTH_OK:
            c.close()
            raise PermissionError("PIN이 맞지 않습니다")
        info = P.js(data)
        pid = info.get("id") or peer_hint
        c.peer, c.info, c.authed = pid, info, True
        old = self.cfg["peers"].get(pid, {})
        old.update({"name": info.get("name", host), "os": info.get("os", ""), "host": host, "port": port,
                    "pin": pin, "screen": info.get("screen"), "can": info.get("can", {})})
        self.cfg["peers"][pid] = old
        self.save()
        self._register(c)
        self.loop.create_task(self._reader(c))
        return pid

    async def _accept(self, r, w):
        sock = w.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        c = Conn(self, r, w, outgoing=False)
        try:
            t, data = await asyncio.wait_for(P.read_frame(r), 8)
        except Exception:
            c.close()
            return
        body = P.js(data)
        if t != P.T_AUTH or str(body.get("pin")) != self.cfg["pin"]:
            c.send(P.T_AUTH_FAIL, {"reason": "pin"})
            await c.drain()
            c.close()
            self.say("PIN이 틀린 연결 시도를 거부했습니다")
            return
        c.peer, c.info, c.authed = body.get("id"), body, True
        c.send(P.T_AUTH_OK, self.hello())
        await c.drain()
        # 상대가 먼저 연결해 온 기기도 목록에 기억 (내 쪽에서 다시 연결할 땐 상대 PIN 필요)
        p = self.cfg["peers"].setdefault(c.peer, {})
        p.update({"name": body.get("name", "기기"), "os": body.get("os", ""), "screen": body.get("screen"),
                  "can": body.get("can", {})})
        peer_ip = w.get_extra_info("peername")
        if peer_ip and not p.get("host"):
            p["host"] = peer_ip[0]
        self.save()
        self._register(c)
        await self._reader(c)

    def _register(self, c):
        # 블루투스로 붙어 있던 폰이 와이파이로 들어오면 와이파이를 씀
        b = self.ble.pop(c.peer, None)
        if b:
            self.loop.create_task(b.close())
        old = self.conns.get(c.peer)
        # 같은 기기와 연결이 두 개면: 새 것을 쓰고 옛 것은 닫음
        if old and old is not c:
            old.close()
        self.conns[c.peer] = c
        self.ctrl.ready.add(c.peer)
        if isinstance(c.info.get("role"), dict):
            self._apply_peer_role(c.peer, c.info["role"])
        c.send(P.T_ROLE_STATE, self.my_role())
        self.say(f"{c.info.get('name', '기기')} 연결됨")

    async def _reader(self, c):
        try:
            while True:
                t, data = await P.read_frame(c.reader)
                c.last_rx = time.monotonic()
                await self._on_frame(c, t, data)
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        except Exception as e:
            self.say(f"연결 오류: {e}")
        finally:
            self._lost(c)

    def _lost(self, c):
        c.close()
        if c.stream_task:
            c.stream_task.cancel()
        if self.conns.get(c.peer) is c:
            del self.conns[c.peer]
            self.ctrl.peer_gone(c.peer)
            if self.recv_from == c.peer and self.receiver:
                self.receiver.release()
                self.recv_from = None
            if self.monitor and self.monitor["peer"] == c.peer:
                self._stop_monitor_local()
            self.say(f"{c.info.get('name', '기기')} 연결 끊김")

    async def _on_frame(self, c, t, data):
        if t == P.T_PING:
            return
        if t == P.T_INPUT:
            if not self.receiver:
                return
            if not self.feat("accept_control"):
                # 조작받기 꺼짐: 넘어온 커서를 바로 돌려보냄
                now = time.monotonic()
                if now - getattr(self, "_refuse_t", 0) > 0.5:
                    self._refuse_t = now
                    c.send(P.T_EVENT, P.ev_left(0, 0.5))
                    c.send(P.T_ROLE_STATE, self.my_role())
                return
            self.recv_from = c.peer
            for p in P.parse_input(data):
                try:
                    self.receiver.handle(p)
                except Exception as e:
                    self.say(f"입력 재현 오류: {e}")
            return
        if t == P.T_EVENT:
            ev = P.parse_event(data)
            if ev and ev[0] == "left":
                self.ctrl.peer_left(c.peer, ev[2])
            elif ev and ev[0] == "status":
                p = self.cfg["peers"].get(c.peer, {})
                p["phone_mouse"], p["phone_keyboard"] = ev[1], ev[2]
            return
        if t == P.T_CLIP:
            if not self.feat("clip"):
                return
            text = P.js(data).get("text", "")
            if text and self.plat:
                self._clip_from_peer = text
                self._clip_last = text
                self.plat.clip_set(text)
                self.say(f"{c.info.get('name')}에서 클립보드 받음")
            return
        if t == P.T_FILE_BEGIN:
            if not self.feat("files"):
                return
            m = P.js(data)
            name = os.path.basename(m.get("name", "file")) or "file"
            path = self._unique(os.path.join(downloads_dir(), name))
            fid = m.get("id")
            c.files[fid] = {"fp": open(path, "wb"), "path": path, "size": m.get("size", 0), "got": 0}
            self.transfers.insert(0, {"id": fid, "dir": "in", "name": os.path.basename(path), "peer": c.info.get("name"),
                                      "size": m.get("size", 0), "done": 0, "state": "받는 중", "path": path})
            return
        if t == P.T_FILE_DATA:
            fid = data[:16].decode(errors="ignore").strip()
            f = c.files.get(fid)
            if f:
                f["fp"].write(data[16:])
                f["got"] += len(data) - 16
                self._tr_update(fid, done=f["got"])
            return
        if t == P.T_FILE_END:
            fid = P.js(data).get("id")
            f = c.files.pop(fid, None)
            if f:
                f["fp"].close()
                self._tr_update(fid, state="받음", done=f["got"])
                if self.plat and self.feat("notify"):
                    self.plat.notify("파일 받음", f"{os.path.basename(f['path'])} ({c.info.get('name')})")
            return
        if t == P.T_SCREEN_START:
            if not self.feat("view"):
                return
            m = P.js(data)
            if c.stream_task:
                c.stream_task.cancel()
            c.stream_task = self.loop.create_task(self._stream(c, m.get("display", 0), m.get("maxw", 1600),
                                                               m.get("q", 60), m.get("fps", 15)))
            return
        if t == P.T_SCREEN_STOP:
            if c.stream_task:
                c.stream_task.cancel()
                c.stream_task = None
            return
        if t == P.T_FRAME:
            with self.frame_cv:
                n = self.frames.get(c.peer, (0, b""))[0] + 1
                self.frames[c.peer] = (n, bytes(data[4:]))
                self.frame_cv.notify_all()
            return
        if t == P.T_MONITOR_START:
            m = P.js(data)
            self.incoming_monitor = {"peer": c.peer, "display": m.get("display", 0)}
            if self.plat:
                self.plat.open_viewer(c.peer, "monitor", m.get("display", 0))
            self.say(f"{c.info.get('name')}의 보조 모니터로 쓰는 중")
            return
        if t == P.T_MONITOR_STOP:
            # 내가 만든 보조 모니터를 상대(폰·서피스)가 닫았을 때
            if self.monitor and self.monitor["peer"] == c.peer:
                if c.stream_task:
                    c.stream_task.cancel()
                    c.stream_task = None
                self._stop_monitor_local()
                self.say(f"{c.info.get('name')}에서 보조 모니터를 닫았습니다")
                return
            self.incoming_monitor = None
            if self.plat:
                self.plat.close_viewer(c.peer)
            return
        if t == P.T_ROLE:
            m = P.js(data)
            self.set_my_role(m.get("control"), m.get("receive"), by=c.info.get("name", "다른 기기"))
            return
        if t == P.T_ROLE_STATE:
            self._apply_peer_role(c.peer, P.js(data))
            return
        if t == P.T_BATTERY:
            m = P.js(data)
            p = self.cfg["peers"].setdefault(c.peer, {})
            lvl, chg = int(m.get("level", -1)), bool(m.get("charging"))
            p["battery"], p["charging"] = lvl, chg
            low = 0 <= lvl <= 15 and not chg
            if low and not p.get("_low_said") and self.plat and self.feat("notify"):
                self.plat.notify(f"{c.info.get('name')} 배터리 {lvl}%", "충전이 필요합니다")
            p["_low_said"] = low
            return
        if t == P.T_OPEN_URL:
            url = P.js(data).get("url", "")
            if url.startswith(("http://", "https://")) and self.plat:
                self.plat.open_url(url)
                self.say(f"{c.info.get('name')}에서 보낸 페이지를 열었습니다")
            return
        if t == P.T_NOTIFY:
            m = P.js(data)
            m["peer"] = c.peer
            m["from"] = c.info.get("name")
            m["at"] = time.strftime("%H:%M")
            self.notifications.insert(0, m)
            self.notifications = self.notifications[:50]
            if self.plat and self.feat("notify"):
                self.plat.notify(f"{m.get('app', '')} · {m.get('title', '')}".strip(" ·"), m.get("text", ""))
            return

    def _hotkey_handoff(self):
        def go():
            try:
                self.handoff()
            except Exception as e:
                self.say(str(e))
                if self.plat:
                    self.plat.notify("페이지 넘기기", str(e))
        import threading as _t
        _t.Thread(target=go, daemon=True).start()

    # ── 입력 보내기 ──
    def _wake_sender(self):
        if self._wake:
            self.loop.call_soon_threadsafe(self._wake.set)

    async def _sender(self):
        last_ping = 0.0
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), 1.0)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            now = time.monotonic()
            if now - last_ping > 1.0:
                self.ctrl.ping()
                last_ping = now
            peer = self.ctrl.remote
            data = self.ctrl.drain()
            if not data or not peer:
                continue
            self.send_input(peer, data)
            c = self.conns.get(peer)
            if c:
                await c.drain()
            await asyncio.sleep(0.003)

    def send_input(self, peer, data):
        c = self.conns.get(peer)
        if c:
            c.send(P.T_INPUT, data)
            return True
        b = self.ble.get(peer)
        if b:
            b.send_input(data)
            return True
        return False

    def _send_left(self, edge, along):
        c = self.conns.get(self.recv_from)
        if c:
            c.send(P.T_EVENT, P.ev_left(edge, along))

    # ── 연결 유지 ──
    async def _keeper(self):
        while True:
            await asyncio.sleep(2)
            now = time.monotonic()
            for c in list(self.conns.values()):
                c.send(P.T_PING)
                if now - c.last_rx > 10:
                    self._lost(c)
            # 저장된 기기 중 끊긴 것 다시 연결 (내가 PIN을 아는 기기만)
            for pid, p in list(self.cfg["peers"].items()):
                if pid in self.conns or pid in self.ble or not p.get("pin") or p.get("paused"):
                    continue
                host = p.get("host") or self.discovered.get(pid, {}).get("host")
                if not host:
                    continue
                if now - p.get("_tried", 0) < 5:
                    continue
                p["_tried"] = now
                try:
                    await self.connect(host, p.get("port", P.PORT), p["pin"], pid)
                except Exception:
                    pass
            # 폰이 와이파이로 안 잡히면 블루투스로 (키보드·마우스만)
            if self.feat("ble_fallback") and self.plat and self.plat.os != "test":
                for pid, p in list(self.cfg["peers"].items()):
                    if p.get("os") != "android" or pid in self.conns or pid in self.ble or not p.get("pin") or p.get("paused"):
                        continue
                    if now - p.get("_ble_tried", 0) < 20:
                        continue
                    p["_ble_tried"] = now
                    # 와이파이가 막 끊긴 경우를 위해 와이파이 재연결 시도 뒤에 블루투스
                    if now - p.get("_tried", 0) < 3:
                        continue
                    try:
                        from ble_peer import BlePeer
                        await BlePeer(self, pid).connect(p["pin"])
                    except Exception as e:
                        self.say(f"블루투스 연결 실패: {e}")
                    break
            # 와이파이가 다시 되면 블루투스는 정리
            for pid in [k for k in self.ble if k in self.conns]:
                b = self.ble.pop(pid)
                self.loop.create_task(b.close())
            # 화면 보기 창이 닫혔으면 상대에게 그만 보내라고 알림
            for pid, t in list(self.view_alive.items()):
                if time.time() - t > 8:
                    del self.view_alive[pid]
                    c = self.conns.get(pid)
                    if c and not (self.incoming_monitor and self.incoming_monitor["peer"] == pid):
                        c.send(P.T_SCREEN_STOP)

    # ── 클립보드 ──
    def _clip_loop(self):
        while True:
            time.sleep(0.6)
            if not self.plat or not self.feat("clip"):
                continue
            try:
                text = self.plat.clip_get()
            except Exception:
                continue
            if text is None or text == self._clip_last:
                continue
            self._clip_last = text
            if text == self._clip_from_peer:
                continue
            if len(text) > 200000:
                continue
            for c in list(self.conns.values()):
                self.soon(c.send, P.T_CLIP, {"text": text})

    # ── 파일 ──
    @staticmethod
    def _unique(path):
        base, ext = os.path.splitext(path)
        i = 1
        while os.path.exists(path):
            path = f"{base} ({i}){ext}"
            i += 1
        return path

    def _tr_update(self, fid, **kw):
        for t in self.transfers:
            if t["id"] == fid:
                t.update(kw)

    async def send_file(self, peer, path, name=None):
        c = self.conns.get(peer)
        if not c:
            raise ConnectionError("연결되지 않은 기기입니다")
        name = name or os.path.basename(path)
        size = os.path.getsize(path)
        fid = uuid.uuid4().hex[:16]
        self.transfers.insert(0, {"id": fid, "dir": "out", "name": name, "peer": c.info.get("name"), "size": size,
                                  "done": 0, "state": "보내는 중", "path": path})
        c.send(P.T_FILE_BEGIN, {"id": fid, "name": name, "size": size})
        sent = 0
        with open(path, "rb") as f:
            while True:
                chunk = await self.loop.run_in_executor(None, f.read, CHUNK)
                if not chunk:
                    break
                c.send(P.T_FILE_DATA, fid.encode() + chunk)
                await c.drain()
                sent += len(chunk)
                self._tr_update(fid, done=sent)
        c.send(P.T_FILE_END, {"id": fid})
        await c.drain()
        self._tr_update(fid, state="보냄")
        return fid

    # ── 화면 보내기 ──
    async def _stream(self, c, display, maxw, q, fps):
        interval = 1.0 / max(1, min(30, fps))
        last = None
        try:
            while not c.closed:
                t0 = time.monotonic()
                try:
                    jpg = await self.loop.run_in_executor(None, self.plat.grab_jpeg, display, maxw, q)
                except Exception as e:
                    self.say(f"화면 캡처 오류: {e} — '화면 기록' 권한을 확인하세요")
                    await asyncio.sleep(2)
                    continue
                if jpg and jpg != last:
                    c.send(P.T_FRAME, display.to_bytes(4, "little") + jpg)
                    await c.drain()
                    last = jpg
                await asyncio.sleep(max(0.0, interval - (time.monotonic() - t0)))
        except asyncio.CancelledError:
            pass

    def request_view(self, peer):
        c = self.conns.get(peer)
        if not c:
            raise ConnectionError("연결되지 않은 기기입니다")
        self.view_alive[peer] = time.time()
        self.soon(c.send, P.T_SCREEN_START, {"display": 0, "maxw": 1600, "q": 60, "fps": 15})

    def stop_view(self, peer):
        c = self.conns.get(peer)
        self.view_alive.pop(peer, None)
        if c:
            self.soon(c.send, P.T_SCREEN_STOP)

    # ── 보조 모니터 (이 컴퓨터 화면을 상대 기기까지 넓힘) ──
    async def start_monitor(self, peer):
        c = self.conns.get(peer)
        if not c:
            raise ConnectionError("연결되지 않은 기기입니다")
        if not (self.plat and self.plat.can_virtual_display):
            raise RuntimeError("이 컴퓨터는 가상 화면을 만들 수 없습니다 (맥에서만 지원)")
        if self.monitor:
            await self.stop_monitor()
        sw, sh = (c.info.get("screen") or [1920, 1080])[:2]
        # 상대 화면 비율에 맞춘 적당한 크기 (너무 크면 전송이 느려짐)
        w = min(1920, sw)
        h = int(w * sh / sw) // 2 * 2
        disp = await self.loop.run_in_executor(None, self.plat.create_virtual_display, w, h)
        self.monitor = {"peer": peer, "display": disp, "w": w, "h": h}
        # 키보드·마우스 공유에서 그 기기는 잠시 빼 둠 (마우스가 맥 화면으로 그대로 넘어가므로)
        c.send(P.T_MONITOR_START, {"display": disp, "w": w, "h": h})
        if c.stream_task:
            c.stream_task.cancel()
        c.stream_task = self.loop.create_task(self._stream(c, disp, w, 65, 20))
        self.say(f"{c.info.get('name')}을(를) 보조 모니터로 쓰는 중")
        return disp

    def _stop_monitor_local(self):
        m, self.monitor = self.monitor, None
        if m and self.plat:
            try:
                self.plat.destroy_virtual_display(m["display"])
            except Exception:
                pass

    async def stop_monitor(self):
        m = self.monitor
        if not m:
            return
        c = self.conns.get(m["peer"])
        if c:
            if c.stream_task:
                c.stream_task.cancel()
                c.stream_task = None
            c.send(P.T_MONITOR_STOP)
        self._stop_monitor_local()

    # ── 알림 답장 · 페이지 넘기기 · 스캔 요청 ──
    def reply(self, peer, key, text):
        c = self.conns.get(peer)
        if not c:
            raise ConnectionError("폰이 연결되어 있지 않습니다")
        self.soon(c.send, P.T_NOTIFY_REPLY, {"key": key, "text": text})
        for n in self.notifications:
            if n.get("key") == key:
                n.setdefault("replies", []).append(text)

    def phone_peer(self):
        """페이지 넘기기·스캔 대상: 지금 조작 중인 폰, 아니면 연결된 첫 폰"""
        if self.ctrl.remote in self.conns and self.cfg["peers"].get(self.ctrl.remote, {}).get("os") == "android":
            return self.ctrl.remote
        for pid, c in self.conns.items():
            if self.cfg["peers"].get(pid, {}).get("os") == "android":
                return pid
        return self.ctrl.remote if self.ctrl.remote in self.conns else None

    def handoff(self, peer=None):
        """이 컴퓨터에서 보던 웹 페이지를 상대 기기에서 열기"""
        peer = peer or self.phone_peer()
        c = self.conns.get(peer)
        if not c:
            raise ConnectionError("페이지를 보낼 기기가 연결되어 있지 않습니다")
        url = self.plat.current_url() if self.plat else None
        if not url:
            raise ValueError("보던 웹 페이지 주소를 찾지 못했습니다. 주소창의 주소를 복사한 뒤 다시 눌러 주세요")
        self.soon(c.send, P.T_OPEN_URL, {"url": url})
        self.say(f"{c.info.get('name')}에서 열기: {url[:60]}")
        if self.plat and self.feat("notify"):
            self.plat.notify("페이지를 보냈습니다", f"{c.info.get('name')}에서 열립니다")
        return url

    def request_scan(self, peer=None):
        peer = peer or self.phone_peer()
        c = self.conns.get(peer)
        if not c or self.cfg["peers"].get(peer, {}).get("os") != "android":
            raise ConnectionError("폴드7이 연결되어 있지 않습니다")
        self.soon(c.send, P.T_SCAN_REQUEST, {})

    # ── 화면 보기 창에서 상대 조작 ──
    def view_input(self, peer, data):
        c = self.conns.get(peer)
        if c:
            self.soon(c.send, P.T_INPUT, data)

    # ── 설정 바꾸기 ──
    def set_layout(self, side, peer):
        lay = self.cfg["layout"]
        for s in list(lay):
            if lay[s] == peer or s == side:
                del lay[s]
        if peer:
            lay[side] = peer
        self.ctrl.layout = dict(lay)
        self.save()

    def set_feature(self, k, v):
        self.cfg["features"][k] = bool(v)
        if k in ("kvm", "receive_only"):
            self.ctrl.enabled = self.feat("kvm") and not self.feat("receive_only")
            if not self.ctrl.enabled:
                self.ctrl.exit()
            for cc in list(self.conns.values()):
                self.soon(cc.send, P.T_ROLE_STATE, self.my_role())
        if k == "autostart" and self.plat:
            try:
                self.plat.set_autostart(bool(v))
            except Exception as e:
                self.say(f"자동 실행 설정 실패: {e}")
        if k == "right_cmd_hangul" and self.plat and self.plat.injector:
            self.plat.injector.right_cmd_hangul = bool(v)
        self.save()

    def forget(self, peer):
        self.cfg["peers"].pop(peer, None)
        for s in [s for s, p in self.cfg["layout"].items() if p == peer]:
            del self.cfg["layout"][s]
        self.ctrl.layout = dict(self.cfg["layout"])
        c = self.conns.get(peer)
        if c:
            self.soon(self._lost, c)
        self.save()

    def new_pin(self):
        self.cfg["pin"] = f"{random.randint(100000, 999999)}"
        self.save()

    def shutdown(self):
        try:
            self.ctrl.exit()
        except Exception:
            pass
        if self.monitor:
            try:
                self.call(self.stop_monitor(), 3)
            except Exception:
                pass
        if self._zc:
            try:
                self._zc.close()
            except Exception:
                pass
