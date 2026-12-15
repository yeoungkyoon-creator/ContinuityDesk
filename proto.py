"""Continuity 통신 규약 (맥·윈도우·안드로이드 공통).

와이파이: TCP 47821, 한 프레임 = [종류 1바이트][길이 4바이트(LE)][내용]
입력(T_INPUT)의 내용은 FoldLink 때와 같은 작은 패킷 묶음 → 블루투스로도 그대로 보냄.
"""
import json
import struct

PORT = 47821
SERVICE_TYPE = "_continuity._tcp.local."
VERSION = 2

# ── 프레임 종류 ──
T_AUTH, T_AUTH_OK, T_AUTH_FAIL = 0x02, 0x03, 0x04
T_INPUT, T_EVENT = 0x10, 0x11
T_CLIP = 0x20
T_FILE_BEGIN, T_FILE_DATA, T_FILE_END = 0x30, 0x31, 0x32
T_SCREEN_START, T_SCREEN_STOP, T_FRAME = 0x40, 0x41, 0x42
T_MONITOR_START, T_MONITOR_STOP = 0x43, 0x44
T_NOTIFY = 0x50
T_NOTIFY_REPLY = 0x51      # 컴퓨터 → 폰: 알림에 답장 {key, text}
T_OPEN_URL = 0x52          # 상대 기기에서 웹 페이지 열기 {url}
T_BATTERY = 0x53           # 폰 → 컴퓨터: 배터리 {level, charging}
T_SCAN_REQUEST = 0x54      # 컴퓨터 → 폰: 서류 스캔 시작
T_ROLE = 0x55              # 다른 기기의 역할 바꾸기 {control, receive}
T_ROLE_STATE = 0x56        # 내 역할 알림 {control, receive, can_control}
T_PING = 0x60
T_INFO = 0x70

MAX_FRAME = 64 * 1024 * 1024


def frame(t, payload=b""):
    if isinstance(payload, (dict, list)):
        payload = json.dumps(payload, ensure_ascii=False).encode()
    elif isinstance(payload, str):
        payload = payload.encode()
    return struct.pack("<BI", t, len(payload)) + payload


async def read_frame(reader):
    hdr = await reader.readexactly(5)
    t, n = struct.unpack("<BI", hdr)
    if n > MAX_FRAME:
        raise ValueError("너무 큰 프레임")
    data = await reader.readexactly(n) if n else b""
    return t, data


def js(data):
    try:
        return json.loads(data.decode() or "{}")
    except Exception:
        return {}


# ── 입력 패킷 (FoldLink 호환 + 절대 위치) ──
P_MOVE, P_BTN, P_SCROLL, P_KEY, P_ENTER, P_RELEASE_ALL, P_PING, P_AUTH, P_LEAVE, P_ABS = range(1, 11)
E_LEFT, E_AUTH_OK, E_AUTH_FAIL, E_STATUS = 0x81, 0x82, 0x83, 0x84

EDGE_CODE = {"left": 0, "right": 1, "top": 2, "bottom": 3}
# 상대 기기가 내 어느 쪽에 있나 → 그 기기 화면에 들어가는 쪽
ENTRY_FOR_SIDE = {"right": 0, "left": 1, "bottom": 2, "top": 3}
SIDE_FOR_ENTRY = {0: "right", 1: "left", 2: "bottom", 3: "top"}


def _c(v, lo, hi):
    return max(lo, min(hi, int(round(v))))


def pk_move(dx, dy):
    return struct.pack("<Bhh", P_MOVE, _c(dx, -32768, 32767), _c(dy, -32768, 32767))


def pk_btn(btn, down):
    return struct.pack("<BBB", P_BTN, btn, 1 if down else 0)


def pk_scroll(dx, dy):
    return struct.pack("<Bhh", P_SCROLL, _c(dx, -32768, 32767), _c(dy, -32768, 32767))


def pk_key(code, down, flags):
    return struct.pack("<BHBI", P_KEY, code & 0xFFFF, 1 if down else 0, flags & 0xFFFFFFFF)


def pk_enter(edge, along):
    return struct.pack("<BBH", P_ENTER, edge, _c(along * 65535, 0, 65535))


def pk_abs(x, y, display=0):
    """화면 안의 위치(0~1)로 커서 옮기기 — 화면 보기 창·보조 모니터에서 씀"""
    return struct.pack("<BHHI", P_ABS, _c(x * 65535, 0, 65535), _c(y * 65535, 0, 65535), display & 0xFFFFFFFF)


def pk_auth(pin):
    b = pin.encode()[:32]
    return struct.pack("<BB", P_AUTH, len(b)) + b


def pk_simple(kind):
    return bytes([kind])


def parse_input(data):
    """입력 패킷 묶음 해석 → [(종류, 값…)]"""
    out, i, n = [], 0, len(data)
    while i < n:
        t = data[i]
        if t == P_MOVE and i + 5 <= n:
            out.append((t,) + struct.unpack_from("<hh", data, i + 1)); i += 5
        elif t == P_BTN and i + 3 <= n:
            out.append((t, data[i + 1], bool(data[i + 2]))); i += 3
        elif t == P_SCROLL and i + 5 <= n:
            out.append((t,) + struct.unpack_from("<hh", data, i + 1)); i += 5
        elif t == P_KEY and i + 8 <= n:
            code, down, flags = struct.unpack_from("<HBI", data, i + 1)
            out.append((t, code, bool(down), flags)); i += 8
        elif t == P_ENTER and i + 4 <= n:
            edge, along = struct.unpack_from("<BH", data, i + 1)
            out.append((t, edge, along / 65535)); i += 4
        elif t == P_ABS and i + 9 <= n:
            x, y, d = struct.unpack_from("<HHI", data, i + 1)
            out.append((t, x / 65535, y / 65535, d)); i += 9
        elif t == P_AUTH and i + 2 <= n:
            ln = data[i + 1]
            out.append((t, bytes(data[i + 2:i + 2 + ln]).decode(errors="ignore"))); i += 2 + ln
        elif t in (P_RELEASE_ALL, P_PING, P_LEAVE):
            out.append((t,)); i += 1
        else:
            break
    return out


def ev_left(edge, along):
    return struct.pack("<BBH", E_LEFT, edge, _c(along * 65535, 0, 65535))


def parse_event(data):
    if not data:
        return None
    t = data[0]
    if t == E_LEFT and len(data) >= 4:
        edge, along = struct.unpack_from("<BH", data, 1)
        return ("left", edge, along / 65535)
    if t == E_AUTH_OK:
        return ("auth_ok",)
    if t == E_AUTH_FAIL:
        return ("auth_fail",)
    if t == E_STATUS and len(data) >= 2:
        return ("status", bool(data[1] & 1), bool(data[1] & 2))
    return None


# ── 키코드: 통신은 맥 키코드로 통일. 윈도우는 VK ↔ 맥 키코드 변환 ──
VK_TO_MAC = {
    0x41: 0, 0x53: 1, 0x44: 2, 0x46: 3, 0x48: 4, 0x47: 5, 0x5A: 6, 0x58: 7, 0x43: 8, 0x56: 9,
    0x42: 11, 0x51: 12, 0x57: 13, 0x45: 14, 0x52: 15, 0x59: 16, 0x54: 17, 0x31: 18, 0x32: 19,
    0x33: 20, 0x34: 21, 0x36: 22, 0x35: 23, 0xBB: 24, 0x39: 25, 0x37: 26, 0xBD: 27, 0x38: 28,
    0x30: 29, 0xDD: 30, 0x4F: 31, 0x55: 32, 0xDB: 33, 0x49: 34, 0x50: 35, 0x0D: 36, 0x4C: 37,
    0x4A: 38, 0xDE: 39, 0x4B: 40, 0xBA: 41, 0xDC: 42, 0xBC: 43, 0xBF: 44, 0x4E: 45, 0x4D: 46,
    0xBE: 47, 0x09: 48, 0x20: 49, 0xC0: 50, 0x08: 51, 0x1B: 53,
    0xA4: 58, 0xA5: 61, 0x12: 58,          # Alt → Option
    0xA0: 56, 0xA1: 60, 0x10: 56,          # Shift
    0xA2: 55, 0xA3: 54, 0x11: 55,          # Ctrl → ⌘ (윈도우 Ctrl+C = 맥 ⌘C)
    0x5B: 59, 0x5C: 62,                    # Win → Control
    0x14: 57, 0x15: 57,                    # CapsLock, 한/영 → 한/영 키
    0x19: 104,                             # 한자
    0x2E: 117, 0x24: 115, 0x23: 119, 0x21: 116, 0x22: 121,
    0x25: 123, 0x27: 124, 0x28: 125, 0x26: 126,
    0x70: 122, 0x71: 120, 0x72: 99, 0x73: 118, 0x74: 96, 0x75: 97, 0x76: 98, 0x77: 100,
    0x78: 101, 0x79: 109, 0x7A: 103, 0x7B: 111,
    0x60: 82, 0x61: 83, 0x62: 84, 0x63: 85, 0x64: 86, 0x65: 87, 0x66: 88, 0x67: 89, 0x68: 91, 0x69: 92,
    0x6A: 67, 0x6B: 69, 0x6D: 78, 0x6E: 65, 0x6F: 75,
}
MAC_TO_VK = {}
for _vk, _m in VK_TO_MAC.items():
    MAC_TO_VK.setdefault(_m, _vk)
MAC_TO_VK.update({55: 0xA2, 54: 0x15, 56: 0xA0, 60: 0xA1, 58: 0xA4, 61: 0xA5, 59: 0xA2, 62: 0xA3,
                  57: 0x15, 102: 0x15, 104: 0x19, 76: 0x0D})
# 맥 쪽 수정키 플래그
F_SHIFT, F_CTRL, F_OPT, F_CMD, F_CAPS = 0x20000, 0x40000, 0x80000, 0x100000, 0x10000
MOD_MASK = {56: F_SHIFT, 60: F_SHIFT, 59: F_CTRL, 62: F_CTRL, 58: F_OPT, 61: F_OPT, 55: F_CMD, 54: F_CMD, 63: 0x800000}
HANGUL_KEYS = (57, 102, 104)
