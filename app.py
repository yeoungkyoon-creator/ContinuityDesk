"""Continuity — 맥·서피스(윈도우)·폴드7을 한 책상처럼.

실행하면 이 컴퓨터에서만 열리는 설정 화면(http://127.0.0.1:47830)을 앱 창으로 엽니다.
"""
import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from plat_base import UI_PORT, browser_app_window  # noqa: E402


def already_running():
    s = socket.socket()
    try:
        s.settimeout(0.3)
        s.connect(("127.0.0.1", UI_PORT))
        return True
    except OSError:
        return False
    finally:
        s.close()


_LOCK = None


def take_lock():
    """한 번에 하나만 켜지게: 잠금 파일을 쥐고 있는 동안 다른 Continuity는 켜지지 않음.
    (윈도우는 같은 포트를 여러 프로그램이 함께 열 수 있어서 포트 검사만으로는 막지 못함)"""
    global _LOCK
    if os.name == "nt":
        base = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Continuity")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/Continuity")
    else:
        base = os.path.join(os.path.expanduser("~"), ".config", "continuity")
    os.makedirs(base, exist_ok=True)
    f = open(os.path.join(base, "running.lock"), "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _LOCK = f
    return True


def main():
    if not take_lock():
        # 이미 켜져 있으면 설정 창만 다시 열기 (잠깐 켜지는 중이면 조금 기다림)
        for _ in range(20):
            if already_running():
                break
            time.sleep(0.3)
        if "--hidden" not in sys.argv:
            browser_app_window(f"http://127.0.0.1:{UI_PORT}/")
        return
    if already_running():
        # 이미 켜져 있으면 설정 창만 다시 열기
        browser_app_window(f"http://127.0.0.1:{UI_PORT}/")
        return
    if sys.platform == "darwin":
        from plat_mac import MacPlatform as Plat
    elif os.name == "nt":
        from plat_win import WinPlatform as Plat
    else:
        from plat_base import FakePlatform as Plat
    plat = Plat()
    from node import Node
    import webui
    node = Node(plat)
    node.start()
    if node.feat("receive_only"):
        ok = True   # 조작만 받는 컴퓨터: 이 컴퓨터의 키보드·마우스는 가로채지 않음
        node.say("이 컴퓨터는 조작만 받습니다 (다른 기기에서 넘어온 키보드·마우스로 움직임).")
    else:
        ok = plat.start_capture(node.ctrl) if hasattr(plat, "start_capture") else False
        node._capture_on = bool(ok)
    if not ok:
        node.say("키보드·마우스를 가로챌 권한이 없습니다. 설정 화면의 '권한' 안내를 따라 주세요.")
    webui.serve(node, UI_PORT)
    if "--hidden" not in sys.argv:
        browser_app_window(f"http://127.0.0.1:{UI_PORT}/")
    if sys.platform == "darwin":
        # 맥: 메뉴 막대 아이콘 + 메인 스레드 이벤트 루프 (가상 화면·입력 소스 전환에 필요)
        from plat_mac import run_menubar
        run_menubar(f"http://127.0.0.1:{UI_PORT}/", node)
    else:
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    node.shutdown()


if __name__ == "__main__":
    main()
