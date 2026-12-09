// ContinuityDeskHelper (Windows x64 / ARM64)
// .NET Framework 4.8 기본 컴파일러(csc, C# 5)로 빌드 → AnyCPU라 서피스 ARM64에서도 그대로 실행됨
// 표준입력으로 JSON 명령을 받고, 결과·이벤트를 표준출력으로 JSON 한 줄씩 보냄
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using INPUT = Native.INPUT;

static class Native
{
    [StructLayout(LayoutKind.Sequential)]
    public struct MOUSEINPUT { public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    public struct KEYBDINPUT { public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    public struct HARDWAREINPUT { public uint uMsg; public ushort wParamL; public ushort wParamH; }
    [StructLayout(LayoutKind.Explicit)]
    public struct InputUnion
    {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
        [FieldOffset(0)] public HARDWAREINPUT hi;
    }
    [StructLayout(LayoutKind.Sequential)]
    public struct INPUT { public uint type; public InputUnion u; }

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT { public int x; public int y; }
    [StructLayout(LayoutKind.Sequential)]
    public struct MSLLHOOKSTRUCT { public POINT pt; public uint mouseData; public uint flags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    public struct KBDLLHOOKSTRUCT { public uint vkCode; public uint scanCode; public uint flags; public uint time; public IntPtr dwExtraInfo; }
    [StructLayout(LayoutKind.Sequential)]
    public struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public POINT pt; }

    public delegate IntPtr HookProc(int nCode, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)] public static extern uint SendInput(uint n, INPUT[] inputs, int size);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] public static extern int GetSystemMetrics(int i);
    [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr SetWindowsHookEx(int idHook, HookProc fn, IntPtr hMod, uint threadId);
    [DllImport("user32.dll")] public static extern bool UnhookWindowsHookEx(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr CallNextHookEx(IntPtr h, int nCode, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] public static extern int GetMessage(out MSG msg, IntPtr hwnd, uint min, uint max);
    [DllImport("user32.dll")] public static extern bool TranslateMessage(ref MSG msg);
    [DllImport("user32.dll")] public static extern IntPtr DispatchMessage(ref MSG msg);
    [DllImport("kernel32.dll")] public static extern IntPtr GetModuleHandle(string name);
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v);
}

static class Program
{
    const uint INPUT_MOUSE = 0, INPUT_KEYBOARD = 1;
    const uint MOVE = 0x1, LDOWN = 0x2, LUP = 0x4, RDOWN = 0x8, RUP = 0x10, MDOWN = 0x20, MUP = 0x40;
    const uint WHEEL = 0x800, HWHEEL = 0x1000, VIRTUALDESK = 0x4000, ABSOLUTE = 0x8000;
    const uint KEYUP = 0x2, SCANCODE = 0x8, EXTENDED = 0x1;
    static readonly IntPtr MAGIC = new IntPtr(0x444C4B48);

    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    static readonly BlockingCollection<string> OutQ = new BlockingCollection<string>();
    static readonly object Lock = new object();

    // DOM code -> (스캔코드 | 0x100 이면 확장키)
    static readonly Dictionary<string, int> CodeToScan = new Dictionary<string, int>();
    static readonly Dictionary<int, string> ScanToCode = new Dictionary<int, string>();
    static readonly Dictionary<string, ushort> CodeToVk = new Dictionary<string, ushort>();

    static void Add(string code, int scan) { CodeToScan[code] = scan; if (!ScanToCode.ContainsKey(scan)) ScanToCode[scan] = code; }

    static void BuildTables()
    {
        Add("Escape", 0x01);
        string digits = "1234567890";
        for (int i = 0; i < 10; i++) Add("Digit" + digits[i], 0x02 + i);
        Add("Minus", 0x0C); Add("Equal", 0x0D); Add("Backspace", 0x0E); Add("Tab", 0x0F);
        string row1 = "QWERTYUIOP"; for (int i = 0; i < row1.Length; i++) Add("Key" + row1[i], 0x10 + i);
        Add("BracketLeft", 0x1A); Add("BracketRight", 0x1B); Add("Enter", 0x1C); Add("ControlLeft", 0x1D);
        string row2 = "ASDFGHJKL"; for (int i = 0; i < row2.Length; i++) Add("Key" + row2[i], 0x1E + i);
        Add("Semicolon", 0x27); Add("Quote", 0x28); Add("Backquote", 0x29); Add("ShiftLeft", 0x2A); Add("Backslash", 0x2B);
        string row3 = "ZXCVBNM"; for (int i = 0; i < row3.Length; i++) Add("Key" + row3[i], 0x2C + i);
        Add("Comma", 0x33); Add("Period", 0x34); Add("Slash", 0x35); Add("ShiftRight", 0x36);
        Add("NumpadMultiply", 0x37); Add("AltLeft", 0x38); Add("Space", 0x39); Add("CapsLock", 0x3A);
        for (int i = 0; i < 10; i++) Add("F" + (i + 1), 0x3B + i);
        Add("NumLock", 0x145); Add("ScrollLock", 0x46);
        Add("Numpad7", 0x47); Add("Numpad8", 0x48); Add("Numpad9", 0x49); Add("NumpadSubtract", 0x4A);
        Add("Numpad4", 0x4B); Add("Numpad5", 0x4C); Add("Numpad6", 0x4D); Add("NumpadAdd", 0x4E);
        Add("Numpad1", 0x4F); Add("Numpad2", 0x50); Add("Numpad3", 0x51); Add("Numpad0", 0x52); Add("NumpadDecimal", 0x53);
        Add("IntlBackslash", 0x56); Add("F11", 0x57); Add("F12", 0x58);
        Add("F13", 0x64); Add("F14", 0x65); Add("F15", 0x66); Add("F16", 0x67); Add("F17", 0x68); Add("F18", 0x69); Add("F19", 0x6A);
        Add("IntlRo", 0x73); Add("IntlYen", 0x7D); Add("NumpadEqual", 0x59); Add("NumpadComma", 0x7E);
        // 확장키
        Add("NumpadEnter", 0x11C); Add("ControlRight", 0x11D); Add("NumpadDivide", 0x135); Add("PrintScreen", 0x137);
        Add("AltRight", 0x138); Add("Home", 0x147); Add("ArrowUp", 0x148); Add("PageUp", 0x149); Add("ArrowLeft", 0x14B);
        Add("ArrowRight", 0x14D); Add("End", 0x14F); Add("ArrowDown", 0x150); Add("PageDown", 0x151);
        Add("Insert", 0x152); Add("Delete", 0x153); Add("MetaLeft", 0x15B); Add("MetaRight", 0x15C); Add("ContextMenu", 0x15D);
        Add("AudioVolumeMute", 0x120); Add("AudioVolumeDown", 0x12E); Add("AudioVolumeUp", 0x130);
        // 가상키로 보내는 키 (한/영, 한자)
        CodeToVk["Lang1"] = 0x15; CodeToVk["Lang2"] = 0x19;
        CodeToVk["AudioVolumeMute"] = 0xAD; CodeToVk["AudioVolumeDown"] = 0xAE; CodeToVk["AudioVolumeUp"] = 0xAF;
    }

    static void Out(Dictionary<string, object> obj) { OutQ.Add(Json.Serialize(obj)); }
    static Dictionary<string, object> D(params object[] kv)
    {
        var d = new Dictionary<string, object>();
        for (int i = 0; i + 1 < kv.Length; i += 2) d[(string)kv[i]] = kv[i + 1];
        return d;
    }

    // ───────── 입력 주입 ─────────
    static readonly HashSet<string> KeysDown = new HashSet<string>();
    static readonly HashSet<int> ButtonsDown = new HashSet<int>();

    static void Send(INPUT inp) { Native.SendInput(1, new[] { inp }, Marshal.SizeOf(typeof(Native.INPUT))); }

    static INPUT Mouse(int dx, int dy, uint data, uint flags)
    {
        var i = new INPUT { type = INPUT_MOUSE };
        i.u.mi = new Native.MOUSEINPUT { dx = dx, dy = dy, mouseData = data, dwFlags = flags, dwExtraInfo = MAGIC };
        return i;
    }

    static void MoveTo(int x, int y)
    {
        int vx = Native.GetSystemMetrics(76), vy = Native.GetSystemMetrics(77);
        int vw = Native.GetSystemMetrics(78), vh = Native.GetSystemMetrics(79);
        int nx = (int)Math.Round((x - vx) * 65535.0 / Math.Max(1, vw - 1));
        int ny = (int)Math.Round((y - vy) * 65535.0 / Math.Max(1, vh - 1));
        Send(Mouse(nx, ny, 0, MOVE | ABSOLUTE | VIRTUALDESK));
    }

    static void Button(int b, bool down)
    {
        uint f = b == 0 ? (down ? LDOWN : LUP) : b == 2 ? (down ? RDOWN : RUP) : (down ? MDOWN : MUP);
        if (down) ButtonsDown.Add(b); else ButtonsDown.Remove(b);
        Send(Mouse(0, 0, 0, f));
    }

    static double wheelAccY = 0, wheelAccX = 0;
    static void Wheel(double dx, double dy)
    {
        // 웹 기준(양수=아래) 픽셀 → 윈도우 휠 단위 (한 칸 = 120 ≈ 100px)
        wheelAccY += -dy * 1.2; wheelAccX += dx * 1.2;
        int iy = (int)wheelAccY, ix = (int)wheelAccX;
        wheelAccY -= iy; wheelAccX -= ix;
        if (iy != 0) Send(Mouse(0, 0, unchecked((uint)iy), WHEEL));
        if (ix != 0) Send(Mouse(0, 0, unchecked((uint)ix), HWHEEL));
    }

    static void Key(string code, bool down)
    {
        var i = new INPUT { type = INPUT_KEYBOARD };
        ushort vk;
        int scan;
        if (CodeToVk.TryGetValue(code, out vk) && (code.StartsWith("Lang") || !CodeToScan.ContainsKey(code)))
        {
            i.u.ki = new Native.KEYBDINPUT { wVk = vk, dwFlags = down ? 0 : KEYUP, dwExtraInfo = MAGIC };
        }
        else if (CodeToScan.TryGetValue(code, out scan))
        {
            uint f = SCANCODE | (down ? 0 : KEYUP) | ((scan & 0x100) != 0 ? EXTENDED : 0);
            i.u.ki = new Native.KEYBDINPUT { wScan = (ushort)(scan & 0xFF), dwFlags = f, dwExtraInfo = MAGIC };
        }
        else return;
        if (down) KeysDown.Add(code); else KeysDown.Remove(code);
        Send(i);
    }

    static void ReleaseAll()
    {
        foreach (var b in new List<int>(ButtonsDown)) Button(b, false);
        foreach (var k in new List<string>(KeysDown)) Key(k, false);
    }

    // ───────── 입력 가로채기 (유니버설 컨트롤) ─────────
    static volatile bool grabbing = false;
    static Native.POINT frozen;
    static Native.HookProc mouseProc, keyProc; // GC 방지
    static IntPtr mouseHook, keyHook;
    static bool ctrlDown, altDown;

    static IntPtr MouseHook(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0 && grabbing)
        {
            var h = (Native.MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(Native.MSLLHOOKSTRUCT));
            if ((h.flags & 0x1) == 0) // 주입된 이벤트가 아니면
            {
                int msg = wParam.ToInt32();
                switch (msg)
                {
                    case 0x200: // WM_MOUSEMOVE
                        int dx = h.pt.x - frozen.x, dy = h.pt.y - frozen.y;
                        if (dx != 0 || dy != 0) Out(D("ev", "rel", "dx", dx, "dy", dy));
                        break;
                    case 0x201: Out(D("ev", "btn", "b", 0, "down", true)); break;
                    case 0x202: Out(D("ev", "btn", "b", 0, "down", false)); break;
                    case 0x204: Out(D("ev", "btn", "b", 2, "down", true)); break;
                    case 0x205: Out(D("ev", "btn", "b", 2, "down", false)); break;
                    case 0x207: Out(D("ev", "btn", "b", 1, "down", true)); break;
                    case 0x208: Out(D("ev", "btn", "b", 1, "down", false)); break;
                    case 0x20A: { short d = (short)(h.mouseData >> 16); Out(D("ev", "wheel", "dx", 0, "dy", (int)Math.Round(-d / 1.2))); break; }
                    case 0x20E: { short d = (short)(h.mouseData >> 16); Out(D("ev", "wheel", "dx", (int)Math.Round(d / 1.2), "dy", 0)); break; }
                }
                return new IntPtr(1); // 내 컴퓨터에는 전달하지 않음
            }
        }
        return Native.CallNextHookEx(mouseHook, nCode, wParam, lParam);
    }

    static IntPtr KeyHook(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0 && grabbing)
        {
            var h = (Native.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(Native.KBDLLHOOKSTRUCT));
            if ((h.flags & 0x10) == 0) // 주입 아님
            {
                bool up = (h.flags & 0x80) != 0;
                string code = null;
                if (h.vkCode == 0x15) code = "Lang1";
                else if (h.vkCode == 0x19) code = "Lang2";
                else
                {
                    int key = (int)(h.scanCode & 0xFF) | (((h.flags & 0x1) != 0) ? 0x100 : 0);
                    // NumLock은 확장 표시가 붙어서 들어옴, Pause 등 무시
                    ScanToCode.TryGetValue(key, out code);
                    if (code == null) ScanToCode.TryGetValue(key & 0xFF, out code);
                }
                if (code == "ControlLeft" || code == "ControlRight") ctrlDown = !up;
                if (code == "AltLeft" || code == "AltRight") altDown = !up;
                if (code == "KeyK" && !up && ctrlDown && altDown) { Out(D("ev", "escape")); return new IntPtr(1); }
                if (code != null) Out(D("ev", "key", "code", code, "down", !up));
                return new IntPtr(1);
            }
        }
        return Native.CallNextHookEx(keyHook, nCode, wParam, lParam);
    }

    static void HookThread()
    {
        mouseProc = MouseHook; keyProc = KeyHook;
        IntPtr mod = Native.GetModuleHandle(null);
        mouseHook = Native.SetWindowsHookEx(14, mouseProc, mod, 0); // WH_MOUSE_LL
        keyHook = Native.SetWindowsHookEx(13, keyProc, mod, 0);     // WH_KEYBOARD_LL
        if (mouseHook == IntPtr.Zero || keyHook == IntPtr.Zero) Out(D("ev", "error", "message", "입력 후킹 실패"));
        Native.MSG m;
        while (Native.GetMessage(out m, IntPtr.Zero, 0, 0) > 0) { Native.TranslateMessage(ref m); Native.DispatchMessage(ref m); }
    }

    // ───────── 명령 처리 ─────────
    static double Num(Dictionary<string, object> m, string k) { object v; return m.TryGetValue(k, out v) && v != null ? Convert.ToDouble(v) : 0; }
    static bool Bool(Dictionary<string, object> m, string k) { object v; return m.TryGetValue(k, out v) && v is bool && (bool)v; }

    static void Handle(Dictionary<string, object> m)
    {
        object cv; m.TryGetValue("c", out cv);
        string c = cv as string ?? "";
        Dictionary<string, object> reply = null;
        switch (c)
        {
            case "move": MoveTo((int)Math.Round(Num(m, "x")), (int)Math.Round(Num(m, "y"))); break;
            case "warp": Native.SetCursorPos((int)Math.Round(Num(m, "x")), (int)Math.Round(Num(m, "y"))); break;
            case "btn": Button((int)Num(m, "b"), Bool(m, "down")); break;
            case "wheel": Wheel(Num(m, "dx"), Num(m, "dy")); break;
            case "key": { object k; m.TryGetValue("code", out k); Key(k as string ?? "", Bool(m, "down")); break; }
            case "release_all": ReleaseAll(); break;
            case "grab_start": Native.GetCursorPos(out frozen); ctrlDown = altDown = false; grabbing = true; break;
            case "grab_stop": grabbing = false; break;
            case "vd_create": reply = D("ok", false, "error", "윈도우는 가상 디스플레이 드라이버를 사용합니다"); break;
            case "vd_destroy": reply = D("ok", true); break;
            case "perm": reply = D("ok", true, "accessibility", true); break;
        }
        object rid;
        if (m.TryGetValue("rid", out rid))
        {
            if (reply == null) reply = D("ok", true);
            reply["rid"] = rid;
            Out(reply);
        }
    }

    static void Main()
    {
        try { if (!Native.SetProcessDpiAwarenessContext(new IntPtr(-4))) Native.SetProcessDPIAware(); }
        catch { try { Native.SetProcessDPIAware(); } catch { } }
        BuildTables();

        var stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
        var writer = new Thread(() => { foreach (var s in OutQ.GetConsumingEnumerable()) stdout.WriteLine(s); }) { IsBackground = true };
        writer.Start();
        var hook = new Thread(HookThread) { IsBackground = true };
        hook.Start();

        Out(D("ev", "ready"));
        var stdin = new StreamReader(Console.OpenStandardInput(), Encoding.UTF8);
        string line;
        while ((line = stdin.ReadLine()) != null)
        {
            try
            {
                var m = Json.DeserializeObject(line) as Dictionary<string, object>;
                if (m != null) Handle(m);
            }
            catch (Exception e) { Out(D("ev", "error", "message", e.Message)); }
        }
        grabbing = false;
        ReleaseAll();
    }
}
