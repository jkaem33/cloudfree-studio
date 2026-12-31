"""Start the installed app for Windows or Linux the way a person does, with its own server, and close its window.

    python scripts/ci/desktop_start_check.py "C:\\Program Files\\Cloudfree Studio\\cloudfree-studio.exe"
    dbus-run-session -- xvfb-run -a python3 scripts/ci/desktop_start_check.py /usr/bin/cloudfree-studio

For the runners of GitHub (desktop.yml): Studio's data go into a new folder, but the app also keeps its window size in the
account, and it needs port 8790. Linux needs python3-xlib. The counterpart for the Mac is scripts/app_smoke.py.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app_smoke import STAY, answer, free, wait  # noqa: E402

PORT = 8790
TITLE = "Cloudfree Studio"
WINDOWS = sys.platform == "win32"


def connected():
    """The other ends of the connections to Studio. The app closes each of its own at once, only the page keeps some."""
    if WINDOWS:
        rows = subprocess.run(["netstat", "-an"], capture_output=True, text=True, check=True).stdout.splitlines()
        found = [row.split() for row in rows]
        return {row[1] for row in found if len(row) == 4 and row[3] == "ESTABLISHED" and row[2].endswith(f":{PORT}")}
    found = [row.split() for table in Path("/proc/net").glob("tcp*") for row in table.read_text().splitlines()]
    return {row[1] for row in found if row[3] == "01" and row[2].endswith(f":{PORT:04X}")}


def page_open():
    before = connected()
    time.sleep(3)
    return before & connected()


def close_window():
    """What the close button of the window does. False if no such window is to be seen."""
    if WINDOWS:
        user = ctypes.WinDLL("user32")
        user.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
        user.FindWindowExW.restype = ctypes.c_void_p
        user.IsWindowVisible.argtypes = [ctypes.c_void_p]
        user.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        window = None
        while window := user.FindWindowExW(None, window, None, TITLE):
            if user.IsWindowVisible(window):
                return bool(user.PostMessageW(window, 0x0010, 0, 0))  # WM_CLOSE
        return False
    from Xlib import X, display
    from Xlib.protocol.event import ClientMessage

    screen = display.Display()
    for window in screen.screen().root.query_tree().children:
        if window.get_wm_name() == TITLE and window.get_attributes().map_state == X.IsViewable:
            close = [screen.intern_atom("WM_DELETE_WINDOW"), X.CurrentTime, 0, 0, 0]
            window.send_event(ClientMessage(window=window, client_type=screen.intern_atom("WM_PROTOCOLS"), data=(32, close)))
            screen.sync()
            return True
    return False


def left(program):
    """The programs of the app that still run: window, supervisor and server."""
    if WINDOWS:
        query = f"(Get-Process | Where-Object Path -like '{program.parent}\\*').Path"
        return subprocess.run(["powershell", "-NoProfile", "-Command", query], capture_output=True, text=True).stdout.split("\n")[:-1]
    found = []
    for link in Path("/proc").glob("[0-9]*/exe"):
        try:
            found.append(os.readlink(link))
        except OSError:
            pass  # ended in the meantime, or of another account
    return [path for path in found if path == str(program) or path.startswith(f"/usr/lib/{TITLE}/")]


def run(program, home):
    log = home / "data/logs/app.log"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STUDIO_", "CLOUDFREE_", "PYTHON"))}
    begin = time.monotonic()
    subprocess.Popen([str(program)], env=env | {"STUDIO_HOME": str(home)}, cwd=home)
    try:
        wait(lambda: not free(PORT), 120, "start")
        status, page = answer(PORT, "/")
        if status != 200 or b'id="root"' not in page:
            raise SystemExit(f"unexpected answer {status}")
        wait(page_open, 60, "Studio's page in the window")
        print(f"page open after {time.monotonic() - begin:.1f} s")
        time.sleep(STAY)
        if not page_open():
            raise SystemExit("the page was gone again")
        wait(close_window, 10, "window")
        wait(lambda: free(PORT), 40, "stop of the server")
        wait(lambda: not left(program), 30, "end of the app")
        if "Server exited (code 0)." not in log.read_text(encoding="utf-8"):
            raise SystemExit("the server did not end cleanly")
        print("closed, nothing left")
    except SystemExit:
        print("still running:", *left(program), sep="\n  ")
        if log.is_file():
            print("app.log:", log.read_text(encoding="utf-8", errors="replace")[-6000:], sep="\n")
        raise


def main():
    program = Path(sys.argv[1]).resolve(strict=True)
    if not free(PORT):
        raise SystemExit(f"Port {PORT} is in use. Nothing was started.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        run(program, Path(home))


if __name__ == "__main__":
    main()
