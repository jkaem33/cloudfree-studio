"""Run a worker script that must not outlive Studio: python -IB worker_host.py script.py arguments ...

If the server is killed hard, macOS and Linux hand its children to another process. The thread
sees that and ends this one. Windows ends it through the job object (platform_support.kill_with_parent).
"""
import os
import runpy
import sys
import threading
import time


def watch(parent):
    while os.getppid() == parent:
        time.sleep(.5)
    os._exit(1)


if __name__ == "__main__":
    threading.Thread(target=watch, args=(os.getppid(),), daemon=True).start()
    if os.name == "nt" and os.environ.get("STUDIO_MODE") in ("offline", "enterprise"):
        from studio_server import guard_windows

        guard_windows.open_new_folders()
    del sys.argv[0]
    runpy.run_path(sys.argv[0], run_name="__main__")
