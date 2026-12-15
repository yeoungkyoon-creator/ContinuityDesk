import sys
"""설정 화면·화면 보기 창을 위한 이 컴퓨터 전용 작은 웹 서버 (127.0.0.1 에서만 열림)."""
import json
import os
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import proto as P

HERE = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))


def peer_list(node):
    out = []
    for pid, p in node.cfg["peers"].items():
        c = node.conns.get(pid)
        side = node.ctrl.side_of(pid)
        out.append({
            "id": pid, "name": p.get("name", "기기"), "os": p.get("os", ""), "host": p.get("host", ""),
            "connected": bool(c) or pid in node.ble, "transport": "와이파이" if c else ("블루투스" if pid in node.ble else ""),
            "side": side, "paired": bool(p.get("pin")), "paused": bool(p.get("paused")),
            "can_monitor_host": bool((p.get("can") or {}).get("monitor_host")),
            "phone_mouse": p.get("phone_mouse"), "phone_keyboard": p.get("phone_keyboard"),
            "battery": p.get("battery", -1), "charging": bool(p.get("charging")),
            "role": ({**p["role"], "control": False, "can_control": False}
                     if p.get("role") and p.get("os") == "android" else p.get("role")) or {"control": p.get("os") != "android", "receive": True,
                                       "can_control": p.get("os") != "android"},
            "viewing": pid in node.view_alive, "monitor": bool(node.monitor and node.monitor["peer"] == pid),
        })
    out.sort(key=lambda d: (not d["connected"], d["name"]))
    return out


def _perm(node, plat):
    p = dict(plat.permissions()) if plat and hasattr(plat, "permissions") else {}
    # 조작만 받는 윈도우: 이 컴퓨터 키보드·마우스를 가로채지 않으므로 권한이 필요 없음
    if node.feat("receive_only") and sys.platform != "darwin":
        p["input"] = True
    return p


def state(node):
    plat = node.plat
    disc = [{"id": k, **{kk: vv for kk, vv in v.items() if kk != "seen"}} for k, v in node.discovered.items()
            if k not in node.cfg["peers"] and time.time() - v.get("seen", 0) < 120]
    return {
        "me": {"id": node.cfg["id"], "name": node.cfg["name"], "os": plat.os if plat else "test",
               "pin": node.cfg["pin"], "ip": node._my_ip(), "screen": plat.screen_size() if plat else None,
               "can_monitor_host": bool(plat and plat.can_virtual_display), "role": node.my_role()},
        "peers": peer_list(node), "discovered": disc,
        "layout": node.cfg["layout"], "features": node.cfg["features"],
        "remote": node.ctrl.remote, "receiving_from": node.recv_from if node.receiver and node.receiver.active else None,
        "transfers": node.transfers[:20], "notifications": node.notifications[:30],
        "log": node.log[-12:], "perm": _perm(node, plat),
        "monitor": node.monitor, "incoming_monitor": node.incoming_monitor,
        "downloads": os.path.join(os.path.expanduser("~"), "Downloads", "Continuity"),
    }


class Handler(BaseHTTPRequestHandler):
    node = None
    server_version = "Continuity"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _local_only(self):
        # 다른 웹사이트가 이 화면을 몰래 조작하지 못하게: 이 컴퓨터에서 연 화면만 허용
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        ok_host = host.startswith("127.0.0.1:") or host.startswith("localhost:")
        ok_origin = origin is None or origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:")
        if not (ok_host and ok_origin):
            self._send(403, {"error": "forbidden"})
            return False
        return True

    def do_GET(self):
        if not self._local_only():
            return
        u = urllib.parse.urlparse(self.path)
        path = u.path
        if path in ("/", "/index.html"):
            return self._file("ui.html")
        if path == "/view.html":
            return self._file("view.html")
        if path == "/api/state":
            return self._send(200, state(self.node))
        if path.startswith("/view/") and path.endswith(".mjpg"):
            return self._mjpeg(path[6:-5])
        if path.startswith("/next/"):
            return self._next(path[6:], int(urllib.parse.parse_qs(u.query).get("after", ["0"])[0]))
        if path.startswith("/frame/") and path.endswith(".jpg"):
            f = self.node.frames.get(path[7:-4])
            return self._send(200, f[1], "image/jpeg") if f else self._send(404, {"error": "no frame"})
        self._send(404, {"error": "not found"})

    def _file(self, name):
        with open(os.path.join(HERE, name), "rb") as f:
            self._send(200, f.read(), "text/html; charset=utf-8")

    def _next(self, peer, after):
        """다음 화면 한 장 (새 장이 올 때까지 최대 5초 기다림)"""
        node = self.node
        with node.frame_cv:
            node.frame_cv.wait_for(lambda: node.frames.get(peer, (0,))[0] != after, timeout=5)
            n, jpg = node.frames.get(peer, (0, b""))
        if not jpg or n == after:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(jpg)))
        self.send_header("X-Frame", str(n))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(jpg)

    def _mjpeg(self, peer):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        node = self.node
        last = -1
        try:
            self.wfile.write(b"--frame\r\n")
            while True:
                with node.frame_cv:
                    node.frame_cv.wait_for(lambda: node.frames.get(peer, (0,))[0] != last, timeout=5)
                    n, jpg = node.frames.get(peer, (0, b""))
                if n == last or not jpg:
                    continue
                last = n
                # 각 장 끝에 바로 다음 경계를 붙여야 브라우저가 즉시 그림 (화면이 멈춰 있어도)
                self.wfile.write(b"Content-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() +
                                 b"\r\n\r\n" + jpg + b"\r\n--frame\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def do_POST(self):
        if not self._local_only():
            return
        n = int(self.headers.get("Content-Length") or 0)
        path = urllib.parse.urlparse(self.path).path
        node = self.node
        if path == "/api/file":
            return self._upload(n)
        raw = self.rfile.read(n) if n else b""
        if path == "/api/viewinput":
            node.view_input(self.headers.get("X-Peer", ""), raw)
            return self._send(200, {"ok": True})
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        try:
            r = self._api(path, body)
        except Exception as e:
            return self._send(200, {"ok": False, "error": str(e)})
        self._send(200, r if r is not None else {"ok": True})

    def _api(self, path, b):
        node = self.node
        if path == "/api/pair":
            host, pin = b.get("host"), str(b.get("pin", "")).strip()
            port = P.PORT
            if b.get("id") in node.discovered:
                d = node.discovered[b["id"]]
                host, port = d["host"], d.get("port", P.PORT)
            if not host:
                raise ValueError("기기를 고르거나 주소를 입력하세요")
            if ":" in host:
                host, port = host.rsplit(":", 1)
                port = int(port)
            pid = node.call(node.connect(host, port, pin, b.get("id")), 15)
            return {"ok": True, "id": pid}
        if path == "/api/layout":
            node.set_layout(b.get("side"), b.get("peer")); return
        if path == "/api/feature":
            node.set_feature(b["k"], b["v"]); return
        if path == "/api/forget":
            node.forget(b["peer"]); return
        if path == "/api/pause":
            p = node.cfg["peers"].get(b["peer"], {})
            p["paused"] = bool(b.get("paused"))
            node.save()
            c = node.conns.get(b["peer"])
            if c and p["paused"]:
                node.soon(node._lost, c)
            return
        if path == "/api/newpin":
            node.new_pin(); return
        if path == "/api/rename":
            node.cfg["name"] = (b.get("name") or node.cfg["name"])[:30]; node.save(); return
        if path == "/api/go":
            peer = b.get("peer")
            if peer:
                node.ctrl.enter(peer)
            else:
                node.ctrl.exit()
            return
        if path == "/api/view/start":
            node.request_view(b["peer"])
            node.plat.open_viewer(b["peer"], "view", 0)
            return
        if path == "/api/view/alive":
            if b.get("peer") in node.conns:
                node.view_alive[b["peer"]] = time.time()
            return {"ok": True, "connected": b.get("peer") in node.conns,
                    "monitor": bool(node.incoming_monitor and node.incoming_monitor["peer"] == b.get("peer"))}
        if path == "/api/view/stop":
            node.stop_view(b["peer"]); return
        if path == "/api/monitor/start":
            d = node.call(node.start_monitor(b["peer"]), 20)
            return {"ok": True, "display": d}
        if path == "/api/monitor/stop":
            node.call(node.stop_monitor(), 10); return
        if path == "/api/clip/send":
            text = node.plat.clip_get() if node.plat else None
            if not text:
                raise ValueError("이 컴퓨터 클립보드에 글자가 없습니다")
            c = node.conns.get(b["peer"])
            if not c:
                raise ConnectionError("연결되지 않은 기기입니다")
            node.soon(c.send, P.T_CLIP, {"text": text})
            return
        if path == "/api/notify/reply":
            text = (b.get("text") or "").strip()
            if not text:
                raise ValueError("답장 내용을 쓰세요")
            node.reply(b["peer"], b["key"], text)
            return
        if path == "/api/handoff":
            return {"ok": True, "url": node.handoff(b.get("peer"))}
        if path == "/api/scan":
            node.request_scan(b.get("peer"))
            return
        if path == "/api/open_downloads":
            node.plat.open_folder(os.path.join(os.path.expanduser("~"), "Downloads", "Continuity")); return
        if path == "/api/role":
            v = lambda k: None if b.get(k) is None else bool(b.get(k))
            peer = b.get("peer")
            if peer not in (None, "", "me", node.cfg["id"]) and peer not in node.conns:
                return self._send(409, {"error": "그 기기가 와이파이로 연결돼 있을 때만 바꿀 수 있습니다"})
            node.soon(node.set_role, peer, v("control"), v("receive"))
            return self._send(200, {"ok": True})
        if path == "/api/open_permission":
            node.plat.open_permission(b.get("kind", "accessibility")); return
        if path == "/api/quit":
            threading.Thread(target=lambda: (time.sleep(0.3), node.shutdown(), os._exit(0)), daemon=True).start()
            return
        raise ValueError("알 수 없는 요청")

    def _upload(self, n):
        node = self.node
        peer = self.headers.get("X-Peer", "")
        name = urllib.parse.unquote(self.headers.get("X-Name", "file"))
        fd, tmp = tempfile.mkstemp(prefix="cont_")
        left = n
        with os.fdopen(fd, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(left, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)

        async def go():
            try:
                await node.send_file(peer, tmp, name)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        try:
            node.call(go(), 3600)
            self._send(200, {"ok": True})
        except Exception as e:
            self._send(200, {"ok": False, "error": str(e)})


def serve(node, port):
    Handler.node = node
    if os.name == "nt":
        ThreadingHTTPServer.allow_reuse_address = False   # 윈도우: 같은 포트를 두 번 못 열게
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True, name="webui").start()
    return httpd
