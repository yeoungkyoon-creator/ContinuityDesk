#! python3.12
"""Continuity(윈도우·서피스 ARM64) 깨끗한 새 설치.

압축을 푼 폴더에서 setup_windows.py 더블클릭 (또는  py -3.12 setup_windows.py)

하는 일
 1. 켜져 있는 Continuity·예전 블루투스KVM·ContinuityDesk 를 끕니다.
 2. 예전 프로그램을 모두 지웁니다.
    - 설치 폴더(사용자 폴더\\Continuity) 통째로 (부품 .venv 포함)
    - 설정·연결 정보(%APPDATA%\\Continuity) — 새로 연결합니다
    - 바탕화면·시작 메뉴·시작프로그램의 Continuity / ContinuityDesk / 블루투스KVM 바로가기
    - 윈도우 자동 실행 등록
    - ContinuityDesk 가 깔려 있으면 제거 프로그램 실행
    - 다운로드 폴더에 풀어 둔 예전 폴더(서피스_블루투스KVM, btkvm)
 3. 새 파일을 설치하고 부품을 새로 받은 뒤 실행합니다.

  py -3.12 setup_windows.py --keep-settings   ← 연결 정보(PIN·배치)는 남기고 새로 설치
  (서피스는 '조작만 받기'로 설치됩니다. 서피스에서도 맥을 조작하려면 설정 화면에서 끄면 됩니다.)
"""
import glob
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

HOME = os.path.expanduser("~")
SRC = os.path.dirname(os.path.abspath(__file__))
DEST = os.path.join(HOME, "Continuity")
APPDATA_DIR = os.path.join(os.environ.get("APPDATA") or HOME, "Continuity")
FILES = ["app.py", "node.py", "kvm.py", "proto.py", "webui.py", "plat_base.py", "plat_mac.py", "plat_win.py",
         "ble_peer.py", "ui.html", "view.html", "requirements.txt", "requirements_optional.txt", "icon.ico",
         "README.md", "setup_windows.py"]
# 지울 바로가기·자동 실행 이름 (소문자로 비교)
OLD_NAMES = ("continuity", "continuitydesk", "블루투스kvm", "mac continuity", "btkvm")
# 다운로드 폴더에 풀어 두었던 예전 폴더
OLD_DOWNLOAD_DIRS = ("서피스_블루투스KVM", "btkvm", "Continuity_old")

WIN = os.name == "nt"


def say(msg):
    print(msg, flush=True)


def run(cmd, quiet=False):
    if not quiet:
        say("> " + " ".join(cmd))
    kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if quiet else {}
    return subprocess.call(cmd, **kw)


def ps(script):
    return run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], quiet=True)


def is_inside(path, folder):
    path, folder = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    return path == folder or path.startswith(folder + os.sep)


def force_rmtree(path, tries=5):
    """읽기 전용·잠깐 잠긴 파일까지 지우기. 끝내 못 지운 것이 있으면 False."""
    if not os.path.exists(path):
        return True

    def onerror(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    for _ in range(tries):
        shutil.rmtree(path, onerror=onerror)
        if not os.path.exists(path):
            return True
        time.sleep(1)
    return False


# ---------------------------------------------------------------- 1. 끄기
def stop_old():
    say("· 켜져 있는 Continuity 끄는 중…")
    if not WIN:
        return
    me = os.getpid()
    ps(
        "Get-CimInstance Win32_Process | Where-Object { "
        f"$_.ProcessId -ne {me} -and $_.ParentProcessId -ne {me} -and ("
        "$_.CommandLine -like '*Continuity*app.py*' -or $_.CommandLine -like '*btkvm*' -or "
        "$_.Name -like 'ContinuityDesk*' -or $_.ExecutablePath -like '*ContinuityDesk*' -or "
        f"$_.ExecutablePath -like '{DEST}\\*') " + "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
    )
    time.sleep(1.5)  # 파일 잠금이 풀릴 때까지


# ---------------------------------------------------------------- 2. 지우기
def uninstall_continuitydesk():
    if not WIN:
        return
    import winreg
    roots = [(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall")]
    for root, sub in roots:
        try:
            key = winreg.OpenKey(root, sub)
        except OSError:
            continue
        i = 0
        while True:
            try:
                name = winreg.EnumKey(key, i)
            except OSError:
                break
            i += 1
            try:
                k = winreg.OpenKey(key, name)
                disp = winreg.QueryValueEx(k, "DisplayName")[0]
            except OSError:
                continue
            if "continuitydesk" not in str(disp).lower():
                continue
            cmd = None
            for val in ("QuietUninstallString", "UninstallString"):
                try:
                    cmd = winreg.QueryValueEx(k, val)[0]
                    if val == "UninstallString" and "/S" not in cmd:
                        cmd += " /S"
                    break
                except OSError:
                    pass
            if cmd:
                say(f"· {disp} 제거 중…")
                subprocess.call(cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # 제거 프로그램이 남긴 폴더
    local = os.environ.get("LOCALAPPDATA") or ""
    for p in (os.path.join(local, "Programs", "ContinuityDesk"), os.path.join(local, "continuitydesk-updater"),
              os.path.join(os.environ.get("APPDATA") or "", "ContinuityDesk")):
        if p and os.path.isdir(p):
            force_rmtree(p)


def remove_shortcuts():
    if not WIN:
        return
    folders = []
    for env, parts in (("APPDATA", ("Microsoft", "Windows", "Start Menu", "Programs")),
                       ("APPDATA", ("Microsoft", "Windows", "Start Menu", "Programs", "Startup")),
                       ("PUBLIC", ("Desktop",))):
        base = os.environ.get(env)
        if base:
            folders.append(os.path.join(base, *parts))
    folders.append(os.path.join(HOME, "Desktop"))
    od = os.environ.get("OneDrive")
    if od:
        folders.append(os.path.join(od, "Desktop"))
        folders.append(os.path.join(od, "바탕 화면"))
    n = 0
    for f in folders:
        for lnk in glob.glob(os.path.join(f, "*.lnk")):
            stem = os.path.splitext(os.path.basename(lnk))[0].lower()
            if stem.startswith(OLD_NAMES):
                try:
                    os.remove(lnk)
                    n += 1
                except OSError:
                    pass
        sub = os.path.join(f, "ContinuityDesk")  # 시작 메뉴 폴더
        if os.path.isdir(sub):
            force_rmtree(sub)
    say(f"· 예전 바로가기 {n}개 지움")


def remove_autostart():
    if not WIN:
        return
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                         winreg.KEY_ALL_ACCESS)
    except OSError:
        return
    drop, i = [], 0
    while True:
        try:
            name, data, _ = winreg.EnumValue(key, i)
        except OSError:
            break
        i += 1
        text = f"{name} {data}".lower()
        if any(s in text for s in ("continuity", "btkvm", "블루투스kvm")):
            drop.append(name)
    for name in drop:
        try:
            winreg.DeleteValue(key, name)
        except OSError:
            pass
    if drop:
        say(f"· 자동 실행 등록 {len(drop)}개 지움")


def remove_old_folders(keep_settings):
    ok = True
    say(f"· 예전 설치 폴더 지우는 중: {DEST}")
    if not force_rmtree(DEST):
        ok = False
        say("  ! 일부 파일이 사용 중이라 못 지웠습니다.")
    if not keep_settings and os.path.isdir(APPDATA_DIR):
        say(f"· 예전 설정 지우는 중: {APPDATA_DIR}")
        force_rmtree(APPDATA_DIR)
    downloads = os.path.join(HOME, "Downloads")
    for name in OLD_DOWNLOAD_DIRS:
        p = os.path.join(downloads, name)
        if os.path.isdir(p) and not is_inside(SRC, p):
            say(f"· 다운로드의 예전 폴더 지움: {name}")
            force_rmtree(p)
    return ok


# ---------------------------------------------------------------- 3. 설치
def install(src):
    os.makedirs(DEST, exist_ok=True)
    for f in FILES:
        p = os.path.join(src, f)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(DEST, f))
    venv = os.path.join(DEST, ".venv")
    say("· 부품 새로 받는 중… (1~3분)")
    if run([sys.executable, "-m", "venv", venv]) != 0:
        say("파이썬 가상환경을 만들지 못했습니다. 'py -3.12' 로 실행했는지 확인하세요.")
        sys.exit(1)
    py = os.path.join(venv, "Scripts", "python.exe") if WIN else os.path.join(venv, "bin", "python")
    run([py, "-m", "pip", "install", "--upgrade", "pip", "-q"])
    if run([py, "-m", "pip", "install", "-q", "-r", os.path.join(DEST, "requirements.txt")]) != 0:
        say("부품 설치에 실패했습니다. 인터넷 연결을 확인하고 다시 실행하세요.")
        sys.exit(1)
    run([py, "-m", "pip", "install", "-q", "winotify"])
    if run([py, "-m", "pip", "install", "-q", "-r", os.path.join(DEST, "requirements_optional.txt")]) != 0:
        say("(블루투스 부품은 건너뜀 — 와이파이는 그대로 됩니다)")
    return venv


def make_shortcuts(venv):
    pyw = os.path.join(venv, "Scripts", "pythonw.exe")
    target = os.path.join(DEST, "app.py")
    icon = os.path.join(DEST, "icon.ico")
    for folder in ("Desktop", "Programs"):
        ps(
            "$s=(New-Object -ComObject WScript.Shell);"
            f"$d=[Environment]::GetFolderPath('{folder}');"
            "$l=$s.CreateShortcut((Join-Path $d 'Continuity.lnk'));"
            f"$l.TargetPath='{pyw}';$l.Arguments='\"{target}\"';$l.WorkingDirectory='{DEST}';"
            f"$l.IconLocation='{icon}';$l.Description='Continuity';$l.Save()"
        )
    return pyw, target


def set_receive_only():
    """이 컴퓨터(서피스)는 조작을 받는 쪽으로 설정."""
    import json
    path = os.path.join(APPDATA_DIR, "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    cfg.setdefault("features", {})["receive_only"] = True
    os.makedirs(APPDATA_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    say("· 이 컴퓨터를 '조작만 받기'로 설정했습니다")


def main():
    keep = "--keep-settings" in sys.argv
    say("== Continuity 새로 설치 (기존 파일 삭제 후) ==")
    say(f"설치 위치: {DEST}")
    if keep:
        say("연결 정보(PIN·배치)는 남겨 둡니다.")

    # 설치 파일이 지울 폴더 안에 있으면, 먼저 임시 폴더로 옮겨 놓고 진행
    src = SRC
    if is_inside(SRC, DEST):
        tmp = tempfile.mkdtemp(prefix="Continuity_new_")
        for f in FILES:
            p = os.path.join(SRC, f)
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(tmp, f))
        src = tmp
    missing = [f for f in ("app.py", "node.py", "ui.html") if not os.path.exists(os.path.join(src, f))]
    if missing:
        say("새 프로그램 파일이 없습니다: " + ", ".join(missing))
        say("Continuity.zip 압축을 푼 폴더에서 실행해 주세요.")
        sys.exit(1)

    stop_old()
    uninstall_continuitydesk()
    remove_autostart()
    remove_shortcuts()
    if not remove_old_folders(keep):
        say("서피스를 다시 시작한 뒤 이 명령을 한 번 더 실행해 주세요.")
        sys.exit(1)

    venv = install(src)
    if "--control-too" not in sys.argv:
        set_receive_only()
    if not WIN:
        say("✅ (테스트) 설치 끝")
        return
    pyw, target = make_shortcuts(venv)
    say("")
    say("✅ 새로 설치 끝. 예전 파일은 모두 지웠습니다.")
    say("   처음 실행할 때 '방화벽' 창이 뜨면 '개인 네트워크' 허용을 눌러 주세요.")
    if not keep:
        say("   연결 정보도 새로 만들었으니, 맥 설정 화면에서 서피스를 PIN으로 다시 연결해 주세요.")
    subprocess.Popen([pyw, target], cwd=DEST)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        pass
    except Exception as e:  # 더블클릭으로 실행해도 오류를 볼 수 있게
        say(f"오류: {e}")
    if WIN and sys.stdin and sys.stdin.isatty():
        input("\n엔터를 누르면 이 창이 닫힙니다.")
