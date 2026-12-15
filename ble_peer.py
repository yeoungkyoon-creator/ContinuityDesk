"""블루투스 대체 연결 (폴드7 전용): 와이파이가 안 될 때 키보드·마우스만 블루투스로 보냄."""
import asyncio

import proto as P

SERVICE = "7d2a0001-5b1e-4c3f-9d6a-1f0b8e3c5a77"
INPUT = "7d2a0002-5b1e-4c3f-9d6a-1f0b8e3c5a77"
EVENT = "7d2a0003-5b1e-4c3f-9d6a-1f0b8e3c5a77"


class BlePeer:
    def __init__(self, node, peer_id):
        self.node, self.peer = node, peer_id
        self.client = None
        self._auth = None

    def send_input(self, data):
        c = self.client
        if not c:
            return
        size = max(20, (getattr(c, "mtu_size", 23) or 23) - 3)

        async def go():
            try:
                for i in range(0, len(data), size):
                    await c.write_gatt_char(INPUT, data[i:i + size], response=False)
            except Exception:
                pass
        self.node.loop.create_task(go())

    def _notify(self, _ch, data):
        ev = P.parse_event(bytes(data))
        if not ev:
            return
        if ev[0] in ("auth_ok", "auth_fail") and self._auth and not self._auth.done():
            self._auth.set_result(ev[0] == "auth_ok")
        elif ev[0] == "left":
            self.node.ctrl.peer_left(self.peer, ev[2])
        elif ev[0] == "status":
            p = self.node.cfg["peers"].get(self.peer, {})
            p["phone_mouse"], p["phone_keyboard"] = ev[1], ev[2]

    def _gone(self, _c):
        self.client = None
        if self.node.ble.get(self.peer) is self:
            del self.node.ble[self.peer]
            self.node.ctrl.peer_gone(self.peer)
            self.node.say("폴드7 블루투스 연결 끊김")

    async def connect(self, pin):
        from bleak import BleakClient, BleakScanner
        found = await BleakScanner.discover(timeout=5.0, service_uuids=[SERVICE], return_adv=True)
        devs = [d for d, a in found.values() if SERVICE in [u.lower() for u in (a.service_uuids or [])]]
        if not devs:
            return False
        c = BleakClient(devs[0], disconnected_callback=self._gone)
        await c.connect(timeout=15.0)
        await c.start_notify(EVENT, self._notify)
        self._auth = self.node.loop.create_future()
        await c.write_gatt_char(INPUT, P.pk_auth(pin), response=True)
        ok = await asyncio.wait_for(self._auth, 6.0)
        if not ok:
            await c.disconnect()
            return False
        self.client = c
        self.node.ble[self.peer] = self
        self.node.ctrl.ready.add(self.peer)
        self.node.say("폴드7을 블루투스로 연결함 (키보드·마우스만)")
        return True

    async def close(self):
        c, self.client = self.client, None
        if c:
            try:
                await c.disconnect()
            except Exception:
                pass
