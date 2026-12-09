// ContinuityDeskHelper (macOS)
// 표준입력으로 JSON 명령을 한 줄씩 받아 처리하고, 결과·이벤트를 표준출력으로 JSON 한 줄씩 보냄.
//   move/warp/btn/wheel/key/release_all  : 입력 주입
//   grab_start/grab_stop                  : 내 입력을 가로채서 다른 컴퓨터로 (유니버설 컨트롤)
//   vd_create/vd_destroy                  : 가상 모니터
//   perm                                  : 권한 확인
import Foundation
import CoreGraphics
import ApplicationServices
import AppKit

setvbuf(stdout, nil, _IOLBF, 0)

let MAGIC: Int64 = 0x444C_4B48  // 우리가 만든 이벤트 표시 ("DLKH")

func out(_ obj: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: obj),
          var s = String(data: data, encoding: .utf8) else { return }
    s += "\n"
    FileHandle.standardOutput.write(s.data(using: .utf8)!)
}

// ───────── 키 코드 표 (DOM code ↔ macOS 가상 키) ─────────
let codeToKey: [String: CGKeyCode] = [
    "KeyA": 0x00, "KeyS": 0x01, "KeyD": 0x02, "KeyF": 0x03, "KeyH": 0x04, "KeyG": 0x05, "KeyZ": 0x06,
    "KeyX": 0x07, "KeyC": 0x08, "KeyV": 0x09, "IntlBackslash": 0x0A, "KeyB": 0x0B, "KeyQ": 0x0C,
    "KeyW": 0x0D, "KeyE": 0x0E, "KeyR": 0x0F, "KeyY": 0x10, "KeyT": 0x11, "Digit1": 0x12, "Digit2": 0x13,
    "Digit3": 0x14, "Digit4": 0x15, "Digit6": 0x16, "Digit5": 0x17, "Equal": 0x18, "Digit9": 0x19,
    "Digit7": 0x1A, "Minus": 0x1B, "Digit8": 0x1C, "Digit0": 0x1D, "BracketRight": 0x1E, "KeyO": 0x1F,
    "KeyU": 0x20, "BracketLeft": 0x21, "KeyI": 0x22, "KeyP": 0x23, "Enter": 0x24, "KeyL": 0x25,
    "KeyJ": 0x26, "Quote": 0x27, "KeyK": 0x28, "Semicolon": 0x29, "Backslash": 0x2A, "Comma": 0x2B,
    "Slash": 0x2C, "KeyN": 0x2D, "KeyM": 0x2E, "Period": 0x2F, "Tab": 0x30, "Space": 0x31,
    "Backquote": 0x32, "Backspace": 0x33, "Escape": 0x35, "MetaRight": 0x36, "MetaLeft": 0x37,
    "ShiftLeft": 0x38, "CapsLock": 0x39, "AltLeft": 0x3A, "ControlLeft": 0x3B, "ShiftRight": 0x3C,
    "AltRight": 0x3D, "ControlRight": 0x3E, "Fn": 0x3F, "F17": 0x40, "NumpadDecimal": 0x41,
    "NumpadMultiply": 0x43, "NumpadAdd": 0x45, "NumLock": 0x47, "AudioVolumeUp": 0x48,
    "AudioVolumeDown": 0x49, "AudioVolumeMute": 0x4A, "NumpadDivide": 0x4B, "NumpadEnter": 0x4C,
    "NumpadSubtract": 0x4E, "F18": 0x4F, "F19": 0x50, "NumpadEqual": 0x51, "Numpad0": 0x52,
    "Numpad1": 0x53, "Numpad2": 0x54, "Numpad3": 0x55, "Numpad4": 0x56, "Numpad5": 0x57,
    "Numpad6": 0x58, "Numpad7": 0x59, "F20": 0x5A, "Numpad8": 0x5B, "Numpad9": 0x5C, "IntlYen": 0x5D,
    "IntlRo": 0x5E, "NumpadComma": 0x5F, "F5": 0x60, "F6": 0x61, "F7": 0x62, "F3": 0x63, "F8": 0x64,
    "F9": 0x65, "F11": 0x67, "F13": 0x69, "PrintScreen": 0x69, "F16": 0x6A, "F14": 0x6B, "F10": 0x6D,
    "ContextMenu": 0x6E, "F12": 0x6F, "F15": 0x71, "Insert": 0x72, "Help": 0x72, "Home": 0x73,
    "PageUp": 0x74, "Delete": 0x75, "F4": 0x76, "End": 0x77, "F2": 0x78, "PageDown": 0x79, "F1": 0x7A,
    "ArrowLeft": 0x7B, "ArrowRight": 0x7C, "ArrowDown": 0x7D, "ArrowUp": 0x7E,
    "Lang2": 0x66, "Lang1": 0x68
]
var keyToCode: [CGKeyCode: String] = [:]
for (c, k) in codeToKey where keyToCode[k] == nil || c == "F13" || c == "Insert" { keyToCode[k] = c }

let modifierMask: [CGKeyCode: CGEventFlags] = [
    0x38: .maskShift, 0x3C: .maskShift, 0x3B: .maskControl, 0x3E: .maskControl,
    0x3A: .maskAlternate, 0x3D: .maskAlternate, 0x37: .maskCommand, 0x36: .maskCommand,
    0x39: .maskAlphaShift, 0x3F: .maskSecondaryFn
]

// ───────── 입력 주입 ─────────
let src = CGEventSource(stateID: .hidSystemState)
src?.localEventsSuppressionInterval = 0
var pos = CGEvent(source: nil)?.location ?? .zero
var buttonsDown = Set<Int>()
var keysDown = Set<CGKeyCode>()
var flags: CGEventFlags = []
var lastClick: (btn: Int, time: TimeInterval, pos: CGPoint, count: Int64) = (-1, 0, .zero, 0)

func post(_ e: CGEvent?) {
    guard let e = e else { return }
    e.setIntegerValueField(.eventSourceUserData, value: MAGIC)
    e.post(tap: .cghidEventTap)
}

func mouseMove(_ p: CGPoint) {
    pos = p
    var type: CGEventType = .mouseMoved
    var btn: CGMouseButton = .left
    if buttonsDown.contains(0) { type = .leftMouseDragged; btn = .left }
    else if buttonsDown.contains(2) { type = .rightMouseDragged; btn = .right }
    else if !buttonsDown.isEmpty { type = .otherMouseDragged; btn = .center }
    let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: p, mouseButton: btn)
    e?.flags = flags
    post(e)
}

func mouseButton(_ b: Int, _ down: Bool) {
    let types: [(CGEventType, CGEventType, CGMouseButton)] = [
        (.leftMouseDown, .leftMouseUp, .left), (.otherMouseDown, .otherMouseUp, .center), (.rightMouseDown, .rightMouseUp, .right)
    ]
    let idx = (b >= 0 && b <= 2) ? b : 1
    let (dt, ut, mb) = types[idx]
    if down {
        let now = Date().timeIntervalSince1970
        if lastClick.btn == b && now - lastClick.time < 0.4 && hypot(pos.x - lastClick.pos.x, pos.y - lastClick.pos.y) < 6 {
            lastClick.count += 1
        } else { lastClick.count = 1 }
        lastClick.btn = b; lastClick.time = now; lastClick.pos = pos
        buttonsDown.insert(b)
    } else { buttonsDown.remove(b) }
    let e = CGEvent(mouseEventSource: src, mouseType: down ? dt : ut, mouseCursorPosition: pos, mouseButton: mb)
    e?.setIntegerValueField(.mouseEventClickState, value: max(1, lastClick.count))
    if idx == 1 { e?.setIntegerValueField(.mouseEventButtonNumber, value: 2) }
    e?.flags = flags
    post(e)
}

func wheel(_ dx: Int32, _ dy: Int32) {
    // dx, dy: 웹 기준(양수 = 아래/오른쪽으로 스크롤) 픽셀
    let e = CGEvent(scrollWheelEvent2Source: src, units: .pixel, wheelCount: 2, wheel1: -dy, wheel2: -dx, wheel3: 0)
    e?.flags = flags
    post(e)
}

func keyEvent(_ kc: CGKeyCode, _ down: Bool) {
    if let m = modifierMask[kc] {
        if kc == 0x39 { // Caps Lock: 누를 때마다 토글
            if !down { return }
            if flags.contains(.maskAlphaShift) { flags.remove(.maskAlphaShift) } else { flags.insert(.maskAlphaShift) }
        } else if down { flags.insert(m) } else {
            // 반대쪽 같은 키가 눌려 있으면 유지
            let twin = modifierMask.filter { $0.value == m && $0.key != kc }.map { $0.key }
            if !twin.contains(where: { keysDown.contains($0) }) { flags.remove(m) }
        }
        let e = CGEvent(keyboardEventSource: src, virtualKey: kc, keyDown: down)
        e?.type = .flagsChanged
        e?.flags = flags
        if down { keysDown.insert(kc) } else { keysDown.remove(kc) }
        post(e)
        return
    }
    let e = CGEvent(keyboardEventSource: src, virtualKey: kc, keyDown: down)
    e?.flags = flags
    if down { keysDown.insert(kc) } else { keysDown.remove(kc) }
    post(e)
}

func key(_ code: String, _ down: Bool) {
    if code == "Lang1" {   // 윈도우 한/영 → 맥 입력 소스 전환 (Control+Space)
        if down {
            keyEvent(0x3B, true); keyEvent(0x31, true); keyEvent(0x31, false); keyEvent(0x3B, false)
        }
        return
    }
    if code == "Lang2" { return }
    guard let kc = codeToKey[code] else { return }
    keyEvent(kc, down)
}

func releaseAll() {
    for b in buttonsDown { mouseButton(b, false) }
    for k in keysDown where k != 0x39 { keyEvent(k, false) }
    flags.remove([.maskShift, .maskControl, .maskAlternate, .maskCommand, .maskSecondaryFn])
}

func warp(_ p: CGPoint) {
    CGWarpMouseCursorPosition(p)
    CGAssociateMouseAndMouseCursorPosition(1)
    pos = p
    let e = CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left)
    post(e)
}

// ───────── 입력 가로채기 (유니버설 컨트롤) ─────────
var grabbing = false
var tap: CFMachPort?
var grabFlags: CGEventFlags = []

func tapCallback(proxy: CGEventTapProxy, type: CGEventType, event: CGEvent, refcon: UnsafeMutableRawPointer?) -> Unmanaged<CGEvent>? {
    if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
        if let t = tap { CGEvent.tapEnable(tap: t, enable: true) }
        return Unmanaged.passUnretained(event)
    }
    if !grabbing || event.getIntegerValueField(.eventSourceUserData) == MAGIC {
        return Unmanaged.passUnretained(event)
    }
    switch type {
    case .mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged:
        let dx = event.getIntegerValueField(.mouseEventDeltaX)
        let dy = event.getIntegerValueField(.mouseEventDeltaY)
        if dx != 0 || dy != 0 { out(["ev": "rel", "dx": dx, "dy": dy]) }
    case .leftMouseDown: out(["ev": "btn", "b": 0, "down": true])
    case .leftMouseUp: out(["ev": "btn", "b": 0, "down": false])
    case .rightMouseDown: out(["ev": "btn", "b": 2, "down": true])
    case .rightMouseUp: out(["ev": "btn", "b": 2, "down": false])
    case .otherMouseDown, .otherMouseUp:
        let n = event.getIntegerValueField(.mouseEventButtonNumber)
        if n == 2 { out(["ev": "btn", "b": 1, "down": type == .otherMouseDown]) }
    case .scrollWheel:
        var dy = event.getIntegerValueField(.scrollWheelEventPointDeltaAxis1)
        var dx = event.getIntegerValueField(.scrollWheelEventPointDeltaAxis2)
        if dy == 0 && dx == 0 {
            dy = event.getIntegerValueField(.scrollWheelEventDeltaAxis1) * 10
            dx = event.getIntegerValueField(.scrollWheelEventDeltaAxis2) * 10
        }
        out(["ev": "wheel", "dx": -dx, "dy": -dy])
    case .keyDown, .keyUp:
        let kc = CGKeyCode(event.getIntegerValueField(.keyboardEventKeycode))
        let f = event.flags
        // 탈출 단축키: Control+Option+K
        if kc == 0x28 && type == .keyDown && f.contains(.maskControl) && f.contains(.maskAlternate) {
            out(["ev": "escape"])
            return nil
        }
        if let c = keyToCode[kc] { out(["ev": "key", "code": c, "down": type == .keyDown]) }
    case .flagsChanged:
        let kc = CGKeyCode(event.getIntegerValueField(.keyboardEventKeycode))
        if let m = modifierMask[kc], let c = keyToCode[kc] {
            if kc == 0x39 {
                out(["ev": "key", "code": c, "down": true]); out(["ev": "key", "code": c, "down": false])
            } else {
                out(["ev": "key", "code": c, "down": event.flags.contains(m)])
            }
        }
    default:
        return Unmanaged.passUnretained(event)
    }
    return nil  // 내 컴퓨터에는 전달하지 않음
}

func ensureTap() -> Bool {
    if tap != nil { return true }
    var mask: CGEventMask = 0
    let types: [CGEventType] = [.mouseMoved, .leftMouseDown, .leftMouseUp, .rightMouseDown, .rightMouseUp,
                                .otherMouseDown, .otherMouseUp, .leftMouseDragged, .rightMouseDragged,
                                .otherMouseDragged, .scrollWheel, .keyDown, .keyUp, .flagsChanged]
    for t in types { mask |= (1 << CGEventMask(t.rawValue)) }
    guard let t = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap,
                                    eventsOfInterest: mask, callback: tapCallback, userInfo: nil) else {
        return false
    }
    tap = t
    let rl = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, t, 0)
    CFRunLoopAddSource(CFRunLoopGetMain(), rl, .commonModes)
    CGEvent.tapEnable(tap: t, enable: true)
    return true
}

func grabStart() {
    if !ensureTap() {
        out(["ev": "error", "message": "입력 가로채기 실패: 손쉬운 사용 권한이 필요합니다"])
        out(["ev": "escape"])
        return
    }
    grabbing = true
    CGAssociateMouseAndMouseCursorPosition(0)  // 내 커서는 멈춤
}

func grabStop() {
    grabbing = false
    CGAssociateMouseAndMouseCursorPosition(1)
}

// ───────── 가상 모니터 ─────────
var displays: [UInt32: CGVirtualDisplay] = [:]
var serial: UInt32 = 0x4400

func vdCreate(_ w: Int, _ h: Int, _ hz: Double, _ hidpi: Bool, _ name: String) -> [String: Any] {
    let desc = CGVirtualDisplayDescriptor()
    desc.queue = DispatchQueue.main
    desc.name = name
    desc.maxPixelsWide = UInt32(w)
    desc.maxPixelsHigh = UInt32(h)
    // 대략 27인치 기준 물리 크기 (DPI 계산용)
    let ppi = hidpi ? 218.0 : 109.0
    desc.sizeInMillimeters = CGSize(width: Double(w) / ppi * 25.4, height: Double(h) / ppi * 25.4)
    serial += 1
    desc.serialNum = serial
    desc.productID = 0x1234
    desc.vendorID = 0x3456
    desc.terminationHandler = { _, _ in }
    let display = CGVirtualDisplay(descriptor: desc)
    let settings = CGVirtualDisplaySettings()
    settings.hiDPI = hidpi ? 1 : 0
    var modes: [CGVirtualDisplayMode] = []
    if hidpi {
        modes.append(CGVirtualDisplayMode(width: UInt(w / 2), height: UInt(h / 2), refreshRate: hz))
    }
    modes.append(CGVirtualDisplayMode(width: UInt(w), height: UInt(h), refreshRate: hz))
    settings.modes = modes
    if !display.apply(settings) { return ["ok": false, "error": "applySettings 실패"] }
    let id = display.displayID
    if id == 0 { return ["ok": false, "error": "displayID 0"] }
    displays[id] = display
    return ["ok": true, "displayId": Int(id)]
}

// ───────── 명령 처리 ─────────
func num(_ v: Any?) -> Double { (v as? NSNumber)?.doubleValue ?? 0 }

func handle(_ m: [String: Any]) {
    let c = m["c"] as? String ?? ""
    var reply: [String: Any]? = nil
    switch c {
    case "move": mouseMove(CGPoint(x: num(m["x"]), y: num(m["y"])))
    case "warp": warp(CGPoint(x: num(m["x"]), y: num(m["y"])))
    case "btn": mouseButton(Int(num(m["b"])), (m["down"] as? Bool) ?? false)
    case "wheel": wheel(Int32(num(m["dx"])), Int32(num(m["dy"])))
    case "key": key(m["code"] as? String ?? "", (m["down"] as? Bool) ?? false)
    case "release_all": releaseAll()
    case "grab_start": grabStart()
    case "grab_stop": grabStop()
    case "vd_create":
        reply = vdCreate(max(640, Int(num(m["w"]))), max(480, Int(num(m["h"]))), max(30, num(m["hz"])),
                         (m["hidpi"] as? Bool) ?? true, (m["name"] as? String) ?? "ContinuityDesk")
    case "vd_destroy":
        let id = UInt32(num(m["id"]))
        displays.removeValue(forKey: id)
        reply = ["ok": true]
    case "perm":
        reply = ["ok": true, "accessibility": AXIsProcessTrusted()]
    default: break
    }
    if let rid = m["rid"] {
        var r = reply ?? ["ok": true]
        r["rid"] = rid
        out(r)
    }
}

// 표준입력 읽기 (별도 스레드) → 메인 큐에서 처리
Thread.detachNewThread {
    while let line = readLine(strippingNewline: true) {
        guard let data = line.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { continue }
        DispatchQueue.main.async { handle(obj) }
    }
    // 앱이 종료됨
    DispatchQueue.main.async {
        grabStop()
        releaseAll()
        exit(0)
    }
}

out(["ev": "ready", "accessibility": AXIsProcessTrusted()])
_ = NSApplication.shared  // 가상 모니터용 WindowServer 연결
CFRunLoopRun()
