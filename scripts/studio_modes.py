"""Coordinator of the three modes. No external requests and no model inference in this process.

The steps are the same on every system. What macOS does with `sandbox-exec` and `hdiutil` stands in this file and in
`enterprise_launcher.py`; Linux and Windows have their own module (`PC`), with the same functions.
"""

import contextlib
import errno
import hashlib
import hmac
import tempfile
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
SYSTEM = globals().get("simulated_system", sys.platform)  # tests hand in another system (`runpy.run_path`)
PC = vault = None
if SYSTEM == "darwin":
    import fcntl
    import plistlib

    import enterprise_launcher as vault  # noqa: E402

    APP = BASE.parents[1] / "MacOS/Cloudfree"
    ROOT, POLICY = vault.ROOT, vault.POLICY
else:
    if SYSTEM == "win32":
        import modes_windows as PC  # noqa: E402
    else:
        import modes_linux as PC  # noqa: E402

    APP = Path(os.environ.get("CLOUDFREE_APP_BINARY", ""))
    ROOT, POLICY = PC.root(), PC.policy_path()
MODES = ("standard", "offline", "enterprise")
PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SWITCHES = (*MODES, "lock", "backup", "restore", "policy")
STORAGE = ("STUDIO_HOME", "STUDIO_MODELS_DIR", "STUDIO_LAYOUT")
# Same names as AUTOMATION and MEDIA in server/src/studio_server/enterprise.py.
TOOLS = ("chat_image", "workflows", "schedules", "vision", "image", "video", "audio", "adapters")
WARN_DAYS = 7  # the retention notice starts this many days before the workspace expires
# How long another program may keep the encrypted volume open before Studio ejects it by force, in seconds.
FORCE_LOCKED = 10  # the workspace locked: it must not stay readable, and the Mac may be about to sleep
FORCE_ENDED = 60  # a crash or a new policy: the person may be there and still save something
MAX_LOCK = 900  # seconds; longest pause after wrong passphrases
OFFSET_UNIT = 64 * 1024 * 1024  # same value in platform_support.broker_chunks
REQUEST = 32 + 64 + 4  # session secret, catalog checksum, number of blocks already on disk
OUTCOME = 0xFFFFFFFF  # instead of a number of blocks: how did the last transfer of this file end?


class Problem(Exception):
    """A failure with a text of its own in the app (`Text.problem`). `detail` is shown as it is."""

    def __init__(self, key, detail=""):
        super().__init__(key)
        self.key, self.detail = key, str(detail)


if PC:
    PC.Problem = Problem  # one class, so that a failure in there is caught here


class Kept(Problem):
    """The person decided to leave the workspace open, for example to save a file first."""


class PolicyProblem(Problem, ValueError):
    """A policy that is valid JSON, but not one Studio can follow."""


def worker_command(script=BASE / "model_worker.py"):
    return [sys.executable, "-ISB", str(script)]


def policy(path=POLICY):
    if PC:
        if not PC.trusted(path):
            return {}
        return parse_policy(json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique))
    for item in [*reversed(path.parents), path]:
        try:
            st = item.lstat()
        except FileNotFoundError:
            return {}
        if stat.S_ISLNK(st.st_mode) or st.st_uid or st.st_mode & 0o022:
            raise PermissionError(item)
    return parse_policy(json.loads(path.read_text(), object_pairs_hook=unique))


def verify_policy(mode, handed_over):
    """The server's side checks the machine policy again, and the lock, right before Studio runs under them."""
    machine = policy()
    if mode not in MODES or machine.get("force_enterprise") and mode != "enterprise":
        raise PermissionError("Managed mode required")
    if mode == "enterprise" and machine != handed_over:
        raise PermissionError("Security policy changed")
    if mode != "standard" and SYSTEM != "win32":  # on Windows this runs outside the lock; the container has no right in ROOT
        verify_lock()


def verify_lock():
    """In the lock: the rules `enterprise.check_sandbox` does not know must hold too. Raises RuntimeError otherwise."""
    if not PC:
        from studio_server import guard_mac

        guard_mac.check_sandbox(vault.SERVICES + vault.WINDOW_SERVICES)
    # Whoever can write here chooses the mode and the engines of the next start.
    for folder in (ROOT,) if PC else (ROOT, Path.home()):
        probe = folder / f".lock-check-{secrets.token_hex(8)}"
        try:
            probe.touch(exist_ok=False)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.EROFS):
                raise RuntimeError(f"The lock cannot be checked: {exc}") from exc
        else:
            probe.unlink()
            raise RuntimeError(f"The lock does not protect {folder}")


def unique(pairs):
    """JSON keeps the last of two equal keys without a word. A policy must not have a second meaning."""
    keys = [k for k, _ in pairs]
    double = next((k for k in keys if keys.count(k) > 1), None)
    if double:
        raise ValueError(f"{double} (2x)")
    return dict(pairs)


FLAGS = ("force_enterprise", "biometrics", "backup")
NUMBERS = {"retention_days": (0, 3650), "idle_minutes": (1, 60), "max_threads": (1, 64)}
PROFILES = ("enterprise", "custom", "high")
LISTS = ("tools", "models", "downloads")


def shown(value, limit):
    """A wrong value for the message. Longer texts are cut to four characters: a secret may stand in the wrong place."""
    if isinstance(value, (list, dict)):
        return "[…]" if isinstance(value, list) else "{…}"
    if isinstance(value, str) and len(value) > limit:
        value = value[:4] + "…"
    return json.dumps(value, ensure_ascii=False)[:40]


def parse_policy(data):
    def wrong(key, value, allowed, limit=8):
        raise PolicyProblem("policy_value", f"{key}: {shown(value, limit)} ({allowed})")

    if not isinstance(data, dict):
        wrong("policy.json", data, "{…}")
    unknown = [key for key in data if key not in (*FLAGS, *NUMBERS, *LISTS, "profile")]
    if unknown:
        raise PolicyProblem("policy_unknown", ", ".join(shown(key, 40) for key in unknown[:3]))
    for key in FLAGS:
        if type(data.get(key, False)) is not bool:
            wrong(key, data[key], "true, false")
    for key, (lo, hi) in NUMBERS.items():
        if type(data.get(key, lo)) is not int or not lo <= data.get(key, lo) <= hi:
            wrong(key, data[key], f"{lo}–{hi}")
    if data.get("profile", "enterprise") not in PROFILES:
        wrong("profile", data["profile"], ", ".join(PROFILES), 24)
    for key in LISTS:
        names = data.get(key, [])
        if not isinstance(names, list):
            wrong(key, names, "[…]")
        for name in names:
            if not isinstance(name, str) or not name or key == "tools" and name not in TOOLS:
                wrong(key, name, ", ".join(TOOLS) if key == "tools" else "id", 24)
    tools = data.get("tools", [])
    for tool, needed in (("schedules", "workflows"), ("chat_image", "image")):
        if tool in tools and needed not in tools:
            raise PolicyProblem("policy_needs", f"{tool} + {needed}")
    extra = sorted(set(data.get("downloads", [])) - set(data["models"])) if "models" in data else []
    if extra:
        raise PolicyProblem("policy_downloads", ", ".join(shown(name, 40) for name in extra[:3]))
    return data


def platform():
    if not PC:
        return "macos-arm64"
    from studio_server import catalog, hardware

    return catalog.platform_key(hardware.detect())


def approved(config):
    """Transfer jobs by checksum. An id this version does not offer is left out (see `hints`)."""
    if not config.get("downloads") or config.get("profile") == "high":
        return {}
    from studio_server import catalog

    cat = catalog.load()
    jobs = {}
    for eid in config["downloads"]:
        e = cat.get(eid)
        if not e or not e.offered(platform()) or e.retired or not all(cat.url_allowed(f.url) for f in e.files):
            continue
        for f in e.files:
            jobs[f.sha256] = dict(url=f.url, size=f.size, sha256=f.sha256, hosts=cat.hosts, redirects=cat.redirect_hosts)
    return jobs


def hints(config):
    """What in a valid policy will not work as its author probably meant: (text in the app, detail) pairs."""
    from studio_server import catalog, hardware

    found = []
    high = config.get("profile") == "high"
    if high and (config.get("downloads") or config.get("tools")):
        found.append(("high_ignores", ", ".join(k for k in ("downloads", "tools") if config.get(k))))
    cat = catalog.load(all_entries=True)
    listed = {k: config.get(k) for k in ("models", "downloads") if config.get(k) is not None and not (high and k == "downloads")}
    unknown = sorted({i for ids in listed.values() for i in ids if not (e := cat.get(i)) or e.retired or not e.offered(platform())})
    if unknown:
        found.append(("unknown_models", ", ".join(unknown)))
    missing = set()
    for ids in listed.values():
        for entry in filter(None, map(cat.get, ids)):
            for need in entry.requires:
                engine = catalog.engine_for(cat, need, hardware.detect())
                if engine and engine.id not in ids:
                    missing.add(f"{engine.id} ({entry.id})")
    if missing:
        found.append(("needs_engine", ", ".join(sorted(missing))))
    return found


def show_hints(config, seen):
    """Before the passphrase, and only once for each policy."""
    tag = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    if not config or seen.is_symlink() or seen.is_file() and seen.read_text(errors="replace") == tag:
        return
    for key, detail in hints(config):
        notice(key, detail)
    seen.write_text(tag)


def serve(listener, jobs, stop, secret):
    """Send approved files to Studio. The bytes go out as they are; a second request asks how it ended (one byte)."""
    outcomes = {}
    listener.settimeout(0.3)
    while not stop.is_set():
        try:
            conn = listener.accept()
            conn = conn if PC else conn[0]
        except TimeoutError:
            continue
        except OSError:
            return
        with conn:
            try:
                conn.settimeout(3)
                request = bytearray()
                while len(request) < REQUEST:
                    fragment = conn.recv(REQUEST - len(request))
                    if not fragment:
                        break
                    request.extend(fragment)
                if len(request) != REQUEST or not hmac.compare_digest(request[:32], secret):
                    continue
                key = request[32:96].decode("ascii")
                if key not in jobs:
                    continue
                if request[96:] == OUTCOME.to_bytes(4, "big"):
                    conn.sendall(bytes([outcomes.pop(key, 1)]))
                    continue
                # Whole blocks only, and never at or past the end of the file.
                offset = int.from_bytes(request[96:], "big") * OFFSET_UNIT
                if offset and offset >= jobs[key]["size"]:
                    continue
                if PC:
                    job = json.dumps({**jobs[key], "offset": offset}).encode()
                    code = PC.run_worker(worker_command(), {"PATH": os.defpath}, conn, job, stop)
                    outcomes[key] = max(code, 1) if code else 0
                    continue
                conn.setblocking(True)
                with subprocess.Popen(
                    worker_command(), env={"PATH": PATH}, cwd="/", stdin=subprocess.PIPE, stdout=conn, stderr=subprocess.DEVNULL
                ) as child:
                    try:
                        child.stdin.write(json.dumps({**jobs[key], "offset": offset}).encode())
                        child.stdin.close()
                        while child.poll() is None and not stop.wait(0.25):
                            pass
                    finally:
                        if child.poll() is None:
                            child.kill()
                        outcomes[key] = max(child.wait(), 1) if child.returncode else 0
            except (OSError, ValueError):
                continue


def dialog(text):
    """Last resort without the app's own dialogs."""
    if PC:
        return PC.message(text)
    code = 'on run argv\ndisplay dialog (item 1 of argv) with title "Cloudfree Studio" buttons {"OK"} default button 1\nend run'
    subprocess.run(["/usr/bin/osascript", "-e", code, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ask(kind, *details, timeout=None):
    """One native dialog of the app (`ModeDialog.swift`). Returns the answer, or None if the person cancelled."""
    env = {k: os.environ[k] for k in ("USER", "HOME", "LOGNAME", "TMPDIR", "LANG", "CLOUDFREE_LANG") if k in os.environ}
    # On Linux and Windows a window needs much more of the environment (display, session, system folders).
    env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")} if PC else {**env, "PATH": PATH}
    command = [str(APP), "--studio-dialog", kind, *map(str, details)]
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, timeout=timeout)
    if result.returncode == 2:
        return None
    if result.returncode:
        raise RuntimeError("dialog")
    return result.stdout.decode().removesuffix("\n").removesuffix("\r")


def notice(key, detail=""):
    ask("notice", key, detail)


def authorize():
    """False if the person cancelled the administrator prompt or the account may not approve."""
    if PC:
        return PC.authorize()
    code = 'do shell script "/usr/bin/true" with administrator privileges'
    return subprocess.run(["/usr/bin/osascript", "-e", code], stderr=subprocess.DEVNULL).returncode == 0


def identify():
    """Touch ID, if the policy asks for it. False if the person cancelled."""
    if PC:
        raise Problem("biometrics")  # neither system offers it to Studio, and a rule must not be dropped silently
    code = subprocess.run([str(APP), "--studio-auth"]).returncode
    if code == 3:
        raise Problem("biometrics")
    return code == 0


# ---- wrong passphrases -----------------------------------------------------------------
def attempts(path, now=None):
    """(failures, seconds to wait). Survives a restart; a damaged file counts as three failures."""
    now = time.time() if now is None else now
    if path.is_symlink():
        raise Problem("folder", path)
    try:
        raw = json.loads(path.read_text())
        failures, until = (int(raw["failures"]), float(raw["until"])) if isinstance(raw, dict) else (3, float(raw))
        if failures < 0 or until != until:
            raise ValueError("retry")
    except FileNotFoundError:
        return 0, 0
    except (ValueError, KeyError, TypeError, OverflowError):
        failures, until = 3, now + 60
        remember(path, failures, until)
    # A clock that was moved back must not lock the workspace for longer than the longest pause.
    if until > now + MAX_LOCK:
        until = now + MAX_LOCK
        remember(path, failures, until)
    return failures, max(0, until - now)


def remember(path, failures, until):
    tmp = path.with_name(path.name + "." + secrets.token_hex(8))
    tmp.write_text(json.dumps(dict(failures=failures, until=until)))
    tmp.replace(path)


def failed(path, now=None):
    """Every third wrong passphrase starts a pause: 1, 2, 4, 8 and then 15 minutes."""
    now = time.time() if now is None else now
    failures = attempts(path, now)[0] + 1
    pause = min(60 * 2 ** (failures // 3 - 1), MAX_LOCK) if failures % 3 == 0 else 0
    remember(path, failures, now + pause)
    return pause


def unlock(image):
    """The mount point, or None if the person cancelled."""
    retry = image.parent / ".retry"
    state = ""
    while True:
        if PC and PC.own_password:  # the system asks for it, counts wrong ones and never tells Studio
            try:
                return PC.attach(image, None)
            except subprocess.CalledProcessError as exc:
                raise Problem("damaged", message(exc)) from exc
        wait = attempts(retry)[1]
        if wait > 0 and ask("wait", int(wait) + 1) is None:
            return None
        if wait > 0:
            continue
        new = not image.exists()
        password = ask("create") if new else ask("unlock", state)
        if password is None:
            return None
        if new and len(password) < 16:
            continue
        try:
            mount = (PC or vault).attach(image, password.encode())
            retry.unlink(missing_ok=True)
            return mount
        except subprocess.CalledProcessError as exc:
            if new:
                raise Problem("create", message(exc)) from exc
            if not wrong_passphrase(exc):
                raise Problem("damaged", message(exc)) from exc
            failed(retry)
            state = "wrong"
        finally:
            del password


def wrong_passphrase(exc):
    """hdiutil always exits with 1 and speaks the language of macOS. The number of the error is the same everywhere."""
    if PC:
        return PC.wrong_passphrase(exc)
    text = (exc.stderr or b"").decode(errors="replace")
    code = re.search(r"DIHLDiskImageAttach\(\) returned (\d+)", text)
    return code[1] == "80" if code else re.search(r"auth?enti", text, re.IGNORECASE) is not None


def message(exc):
    lines = (exc.stderr or b"").decode(errors="replace").splitlines()
    return next((row.strip() for row in reversed(lines) if row.strip()), f"{Path(str(exc.cmd[0])).name} {exc.returncode}")


# ---- processes and the volume ----------------------------------------------------------
def processes():
    """pid and executable of every process of this user."""
    out = subprocess.run(["/bin/ps", "-xo", "pid=,comm="], capture_output=True, text=True).stdout
    for row in out.splitlines():
        pid, _, name = row.strip().partition(" ")
        if pid.isdigit():
            yield int(pid), name.strip()


def leftovers(session, mount=None):
    """Own processes that outlived the window: same session, or a program of the bundle or volume that keeps the volume busy."""
    busy = set()
    if mount:
        out = subprocess.run(["/usr/sbin/lsof", "-nP", "-t", str(mount)], capture_output=True, text=True).stdout
        busy = {int(p) for p in out.split() if p.isdigit()}
    roots = [str(BASE) + "/"] + ([str(mount) + "/"] if mount else [])
    found = []
    for pid, name in processes():
        if pid == os.getpid():
            continue
        try:
            same = session and os.getsid(pid) == session
        except OSError:
            continue
        if same or pid in busy and any(name.startswith(r) for r in roots):
            found.append(pid)
    return found


def stop_leftovers(session, mount=None):
    if PC:
        return PC.stop_leftovers(session, mount)
    for sig, seconds in ((signal.SIGINT, 8), (signal.SIGTERM, 4), (signal.SIGKILL, 2)):
        pids = leftovers(session, mount)
        for pid in pids:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        end = time.monotonic() + seconds
        while pids and time.monotonic() < end:
            time.sleep(0.2)
            pids = leftovers(session, mount)
        if not pids:
            return


def mounted(image):
    """Device and mount point of an attached image, or None."""
    if PC:
        return PC.mounted(image)
    data = plistlib.loads(subprocess.check_output([vault.HDI, "info", "-plist"]))
    for item in data.get("images", []):
        if Path(item["image-path"]).resolve() == image.resolve():
            entities = item.get("system-entities", [])
            point = next((Path(e["mount-point"]) for e in entities if "mount-point" in e), None)
            device = next((e["dev-entry"] for e in entities if "dev-entry" in e), None)
            return device, point
    return None


def detach(image, target, force=False):
    """True if the volume is closed."""
    if PC:
        return PC.detach(image, force)
    return subprocess.run([vault.HDI, "detach", *(["-force"] if force else []), target], capture_output=True).returncode == 0


# Windows and Linux: a signal must not stop the closing halfway. `orderly` only notes it then.
closing = {"now": False, "asking": False, "signal": 0}


class Interrupted(Exception):
    """The login session ends while the dialog of `close_volume` waits for an answer."""


@contextlib.contextmanager
def undisturbed():
    closing.update(now=True, asking=False, signal=0)
    try:
        yield
    finally:
        closing["now"] = False
    if closing["signal"]:
        raise SystemExit(128 + closing["signal"])


def close_volume(image, limit=0):
    """Detach the encrypted volume. Studio never goes on in another mode while it is open.

    `limit` = seconds after which the dialog ejects by force, because nobody may be there to answer (`FORCE_LOCKED`,
    `FORCE_ENDED`). 0 = the person is there and decides.
    """
    with undisturbed():
        close_now(image, limit)


def ask_to_close(limit):
    closing["asking"] = True
    try:
        if closing["signal"]:
            raise Interrupted
        # The dialog ends itself. macOS can slow it down behind a locked screen, so the supervisor counts too.
        return ask("volume", limit, timeout=limit + 2 if limit else None)
    finally:
        closing["asking"] = False


def close_now(image, limit):
    while True:
        found = mounted(image)
        if not found:
            # Linux: the folder can be gone while the program with the key still runs
            if PC and PC.keepers(image):
                PC.detach(image, force=True)
            return
        device, point = found
        stop_leftovers(None, point)
        target = str(point or device)
        for _ in range(4):
            try:
                if detach(image, target):
                    return
            except Problem:
                break  # Windows: the task itself failed. The one that uses force may still work
            if not mounted(image):
                if PC:  # the folder is gone, but the program with the key still runs
                    detach(image, target, force=True)
                return
            time.sleep(1)
        try:
            answer = ask_to_close(limit)
        except Interrupted:
            answer, limit = None, limit or FORCE_LOCKED
        except (subprocess.TimeoutExpired, RuntimeError, OSError):
            if not limit:
                raise
            answer = None
        if answer is None and not limit:
            raise Kept("volume", target)
        if answer is None:
            answer = "force"  # closing the dialog must not leave a locked workspace readable
        if answer == "force" and detach(image, target, force=True):
            return


THREADS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")


def launch(mode, config, home):
    if PC:
        return launch_pc(mode, config, home)
    keep = ("USER", "LANG", "HOME", "LOGNAME", "TMPDIR", "CLOUDFREE_LANG",
            *((*STORAGE[1:], "CLOUDFREE_TRIAL") if mode != "enterprise" else ()))
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(
        PATH=PATH,
        STUDIO_HOME=str(home),
        STUDIO_MODE=mode,
        STUDIO_UNIFIED="1",
        STUDIO_PINNED=str(int(config.get("force_enterprise", False))),
    )
    command = [str(APP)]
    jobs = {}
    if mode != "standard":
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    if mode == "enterprise":
        tmp = home / "tmp"
        if tmp.is_symlink():
            raise Problem("folder", tmp)
        tmp.mkdir(mode=0o700, exist_ok=True)
        count = str(config.get("max_threads", 4))
        for var in THREADS:
            env[var] = count
        jobs = approved(config)
        for old in home.glob(".broker-*"):
            old.unlink(missing_ok=True)  # a socket from a run that ended without cleaning up
        env.update(
            STUDIO_ENTERPRISE="1",
            TMPDIR=str(tmp) + "/",
            HF_HOME=str(tmp / "hf"),
            XDG_CACHE_HOME=str(tmp / "cache"),
            STUDIO_POLICY=json.dumps(config),
            STUDIO_BROKER=str(home / (".broker-" + secrets.token_hex(8))) if jobs else "",
        )
    stop = threading.Event()
    with socket.socket(socket.AF_UNIX) as listener:
        if jobs:
            listener.bind(env["STUDIO_BROKER"])
            listener.listen(4)
            secret = secrets.token_bytes(32)
            env["STUDIO_BROKER_TOKEN"] = secret.hex()
            thread = threading.Thread(target=serve, args=(listener, jobs, stop, secret), daemon=True)
            thread.start()
        try:
            with tempfile.TemporaryDirectory(dir=env.get("TMPDIR"), ignore_cleanup_errors=True) as work:
                env["TMPDIR"] = work + "/"
                if mode != "standard":
                    command = [*vault.locked(APP, home, env.get("STUDIO_MODELS_DIR") or home, work), *command]
                with subprocess.Popen(command, cwd=APP.parent, env=env, stdout=subprocess.PIPE, start_new_session=True) as ui:
                    previous = signal.signal(signal.SIGTERM, lambda *_: ui.terminate())
                    try:
                        output = ui.stdout.read()
                        code = ui.wait()
                    finally:
                        signal.signal(signal.SIGTERM, previous)
                        stop_leftovers(ui.pid)
            if code:
                raise Problem("crashed", code)
            return wanted(output)
        finally:
            if jobs:
                stop.set()
                thread.join(5)
                Path(env["STUDIO_BROKER"]).unlink(missing_ok=True)


def wanted(output):
    """What the app asks for in its last words: `switch:<mode or action>`. None = the person quit."""
    lines = output.decode(errors="replace").splitlines()
    return next((s[7:] for s in lines if s.startswith("switch:") and s[7:] in SWITCHES), None)


WATCH = 2  # seconds between two looks at the screen lock, the clock and the policy
LOCK_FAILED = 78  # exit code of the app if the network lock was not possible; nothing was started then
ASLEEP = 20  # seconds: a longer gap between two looks means that the computer slept
NUDGE = 20  # seconds the app gets to end by itself after it was told to; then it is ended


def watch(ui, mode, config, stop, told, pause=WATCH, now=time.time):
    """Windows and Linux: tell the app to lock or to start again under a new policy. On the Mac the app sees this itself.

    A policy that cannot be read counts as changed: the next start then says what is wrong with it. `told` gets the
    order: it holds even if the app has to be ended for it.
    """
    before, order, since = now(), None, 0
    while not stop.wait(pause):
        moment = now()
        slept, before = moment - before > ASLEEP + pause, moment
        if order:
            if moment - since > NUDGE:
                PC.kill(ui)
                return
            continue
        try:
            changed = policy() != config
        except (Problem, OSError, ValueError):
            changed = True
        if changed and (mode == "enterprise" or forced()):
            order = b"policy\n"
        elif mode == "enterprise":
            idle = PC.idle_seconds()
            # The page counts down itself. This is only for a page that no longer answers.
            stuck = idle is not None and idle > config.get("idle_minutes", 5) * 60 + 30
            if slept or stuck or PC.locked():
                order = b"lock\n"
        if order:
            since = moment
            told.append(order.decode().strip())
            try:
                ui.stdin.write(order)
                ui.stdin.flush()
            except (OSError, ValueError):
                since = 0  # the app does not listen any more


def forced():
    """Only a policy that pins the computer to Enterprise changes anything for the other modes."""
    try:
        return policy().get("force_enterprise", False)
    except (Problem, OSError, ValueError):
        return True


# What the supervisor, the app and `modes_windows.py serve` tell the server. Never taken from outside.
OWN = ("STUDIO_POLICY", "STUDIO_ENTERPRISE", "STUDIO_ENTERPRISE_KEY", "STUDIO_SHUTDOWN_TOKEN", "STUDIO_POLICY_CHECKED",
       "STUDIO_VAULT_CHECKED", "CLOUDFREE_FOCUS")


def launch_pc(mode, config, home):
    """As `launch`, for Windows and Linux."""
    managed = mode == "enterprise"
    if mode != "standard":
        PC.prepare(mode)
    if mode == "standard":  # as without modes: the settings of the person stay, only the words of this file do not
        env = {k: v for k, v in os.environ.items() if k not in OWN and not k.startswith("STUDIO_BROKER")}
    else:
        keep = ("USER", "LANG", "HOME", "LOGNAME", "CLOUDFREE_LANG", *(() if managed else STORAGE[1:]))
        env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(STUDIO_HOME=str(home), STUDIO_MODE=mode, STUDIO_UNIFIED="1",
               STUDIO_PINNED=str(int(config.get("force_enterprise", False))))
    if mode != "standard":
        env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    jobs = {}
    if managed:
        jobs = approved(config)
        env.update(dict.fromkeys(THREADS, str(config.get("max_threads", 4))),
                   STUDIO_ENTERPRISE="1", STUDIO_POLICY=json.dumps(config))
    stop, address, listener, threads, told = threading.Event(), "", None, [], []
    base = Path(tempfile.gettempdir())
    if mode != "standard":  # inside the folder of the mode, where the locked programs may write
        base = Path(home) / "tmp"
        if base.is_symlink() or base.is_junction():
            raise Problem("folder", base)
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=base, ignore_cleanup_errors=True) as work:
            env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP"), work))
            env.update(PC.environment(mode, Path(home), Path(work)))
            if jobs:
                address, listener = PC.listen(Path(home))
                secret = secrets.token_bytes(32)
                env.update(STUDIO_BROKER=address, STUDIO_BROKER_TOKEN=secret.hex())
                threads.append(threading.Thread(target=serve, args=(listener, jobs, stop, secret), daemon=True))
            with subprocess.Popen(PC.command(APP, mode), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  **PC.popen_options()) as ui:
                threads.append(threading.Thread(target=watch, args=(ui, mode, config, stop, told), daemon=True))
                for thread in threads:
                    thread.start()
                try:
                    output = ui.stdout.read()
                    code = ui.wait()
                finally:
                    stop.set()
                    PC.stop_leftovers(PC.session_id(ui))
        if told:
            return told[0]
        if code == LOCK_FAILED:
            raise Problem("appcontainer" if SYSTEM == "win32" else "namespace")
        if code:
            raise Problem("crashed", code)
        return wanted(output)
    finally:
        stop.set()
        for thread in threads:
            if thread.ident:
                thread.join(5)
        if listener:
            listener.close()


def transition(current, target, config):
    """The mode to go on with. Stays in `current` if the policy or the administrator refuses."""
    if target not in MODES:
        raise ValueError(target)
    if config.get("force_enterprise") and target != "enterprise":
        notice("pinned")
        return current
    if current == "enterprise" and target != "enterprise" and not authorize():
        return current
    return target


# ---- copies of the encrypted workspace -------------------------------------------------
SUFFIX = PC.BACKUP_SUFFIX if PC else ".sparsebundle"


def fingerprint(folder):
    if PC:
        return PC.fingerprint(folder)
    digest = hashlib.sha256()
    for item in sorted(folder.rglob("*")):
        if item.is_symlink():
            raise PermissionError(item)
        if item.is_file():
            digest.update(str(item.relative_to(folder)).encode() + b"\0")
            with item.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def size(folder):
    return sum(f.stat().st_size for f in ([folder] if folder.is_file() else folder.rglob("*")) if f.is_file())


def copy_image(source, target):
    """Copy a closed image and compare every byte. A failed copy leaves nothing behind."""
    if shutil.disk_usage(target.parent).free < size(source) * 1.05:
        raise Problem("space", target.parent)
    work = target.with_name("." + target.name + ".partial")
    try:
        if PC:
            PC.copy(source, work)
        else:
            subprocess.run(["/usr/bin/ditto", str(source), str(work)], check=True, capture_output=True)
        tag = fingerprint(work)
        if tag != fingerprint(source):
            raise Problem("copy", target)
        # The retention period counts from the first day of the content, not from the day of the copy.
        # macOS moves the creation time back with an earlier change time.
        if not PC:
            info = source.stat()
            os.utime(work, (info.st_atime, info.st_birthtime))
            os.utime(work, (info.st_atime, info.st_mtime))
        work.rename(target)
        return tag
    except (OSError, subprocess.CalledProcessError) as exc:
        raise Problem("copy", target) from exc
    finally:
        if work.is_dir():
            shutil.rmtree(work)  # only the partial copy made above
        else:
            work.unlink(missing_ok=True)


def backup(image, folder=None):
    folder = Path(folder) if folder else image.parent
    target = folder / f"Cloudfree-Enterprise-{time.strftime('%Y-%m-%d-%H%M%S')}{SUFFIX}"
    tag = copy_image(image, target)
    target.with_suffix(".sha256").write_text(tag + "\n")
    return target


def restore(image, source, days=0):
    """Put a backup in place of the workspace. The replaced workspace stays next to it, still encrypted."""
    source = Path(source)
    valid = PC.valid(source) if PC else (source / "Info.plist").is_file()
    if source.suffix != SUFFIX or source.is_symlink() or not valid:
        raise Problem("backup_invalid", source)
    note = source.with_suffix(".sha256")
    if note.is_file() and note.read_text().strip() != fingerprint(source):
        raise Problem("backup_changed", source)
    if mounted(source):
        raise Problem("volume", source)
    try:
        left = expiry(source, days)
    except FileNotFoundError as exc:  # no date: nobody could say that it is within the period
        raise Problem("backup_invalid", source) from exc
    if left is not None and left < 0:
        raise Problem("backup_expired", days)
    if SYSTEM == "win32":  # only an administrator may put a file where SYSTEM attaches it
        return PC.restore(image, source)
    incoming = image.with_name("Incoming-" + secrets.token_hex(8) + SUFFIX)
    copy_image(source, incoming)
    kept = None
    if image.exists():
        kept = image.with_name(f"Replaced-{time.strftime('%Y-%m-%d-%H%M%S')}{SUFFIX}")
        image.rename(kept)
    incoming.rename(image)
    return kept


def expiry(image, days, now=None):
    """Whole days until the retention period ends, or None without a limit or a workspace."""
    if not days or not image.exists():
        return None
    now = time.time() if now is None else now
    born = PC.created(image) if PC else image.stat().st_birthtime
    return int((born + 86400 * days - now) // 86400)


def remaining(image, days):
    """`expiry` for what lies in Studio's own folder. Too damaged to have a date: that is a case for a backup."""
    try:
        return expiry(image, days)
    except FileNotFoundError:
        return None


# ---- main loop -------------------------------------------------------------------------
def current_policy():
    try:
        return policy()
    except PolicyProblem:
        raise
    except PermissionError as exc:
        raise Problem("policy_owner", exc) from exc
    except json.JSONDecodeError as exc:
        raise Problem("policy_json", f"{POLICY} ({exc.lineno}:{exc.colno})") from exc
    except (ValueError, OSError) as exc:
        raise Problem("policy_value", exc) from exc


def saved_mode(saved, image):
    """The mode of the last session. A damaged file never leads to a weaker mode by itself."""
    if saved.is_symlink():
        raise Problem("folder", saved)
    if not saved.exists():
        return "enterprise" if image.exists() else "standard"
    try:
        mode = saved.read_text().strip()
    except (OSError, UnicodeDecodeError):
        mode = ""
    return mode if mode in MODES else ask("choose")


def store_mode(saved, mode):
    if saved.exists() and saved.read_text(errors="replace") == mode:
        return
    tmp = saved.with_name(secrets.token_hex(16))
    tmp.write_text(mode)
    tmp.replace(saved)


def data_folder():
    custom = os.environ.get("STUDIO_HOME", "").strip()
    if custom or not PC:
        return Path(custom).expanduser() if custom else Path.home() / "Projekte/studio"
    from studio_server import platform_support

    return platform_support.default_home()


def copies(target, image, days):
    """Backup and restore from inside the Enterprise mode; both need an administrator."""
    folder = ask("folder" if target == "backup" else "archive")
    if folder is None or not authorize():
        return
    try:
        if target == "backup":
            notice("backup_done", backup(image, folder))
        else:
            notice("restore_done", restore(image, folder, days) or "")
    except Problem as exc:
        notice(exc.key, exc.detail)


def rotate(image, days):
    """Move an expired volume to the Trash."""
    if not PC:
        return vault.rotate(image, days, Path.home() / ".Trash")
    if image.is_symlink():
        raise Problem("folder", image)
    left = remaining(image, days)
    if left is not None and left < 0:
        PC.to_trash(image)


def open_workspace(image, config):
    """The mounted workspace, or None if the person cancelled."""
    if mounted(image):
        close_volume(image)  # left open by a crash: only this supervisor holds the lock
    days = config.get("retention_days", 0)
    left = remaining(image, days)
    if left is not None and 0 <= left < WARN_DAYS:
        notice("expires", left)
    rotate(image, days)
    names = ["Replaced-*", "Cloudfree-Enterprise-*"]
    if SYSTEM != "win32":  # a restore that was killed halfway leaves its copy; on Windows that one belongs to the administrator
        names += ["Incoming-*", ".Incoming-*"]
    for old in [item for name in names for item in image.parent.glob(name)]:
        if old.name.endswith((SUFFIX, SUFFIX + ".partial")) and not mounted(old):
            rotate(old, days)
    if left is not None and not image.exists():
        notice("expired", days)
    if config.get("biometrics") and not identify():
        return None
    while True:
        try:
            return unlock(image)
        except Problem as exc:
            if exc.key != "damaged":
                raise
            answer = ask("damaged", exc.detail)
            if answer is None:
                return None
            source = ask("archive") if answer == "restore" else None
            if source and authorize():
                try:
                    restore(image, source, days)
                except Problem as problem:
                    notice(problem.key, problem.detail)  # another backup may work


def session(mode, config, image, saved):
    """One run of the window in one mode. Returns (finished, target)."""
    mount = target = None
    limit = FORCE_ENDED  # after a crash nobody may be there to answer
    if PC and mode != "standard":
        PC.prepare(mode)  # before the passphrase: nobody should create a workspace that cannot be used here
    with contextlib.ExitStack() as after:  # ends after the volume is closed
        # A second process closes the workspace if this one is killed. It is there before the workspace opens, and
        # it stays quiet only after `closed()`.
        guarded = PC and mode == "enterprise"
        closed = after.enter_context(PC.guardian(image, saved.with_name(".lock"))) if guarded else lambda: None
        try:
            if mode == "enterprise":
                show_hints(config, saved.with_name(".hints"))
                mount = open_workspace(image, config)
                if mount is None:
                    return False, None
            if not config.get("force_enterprise"):
                store_mode(saved, mode)
            target = launch(mode, config, mount or data_folder())
            limit = {"lock": FORCE_LOCKED, "policy": FORCE_ENDED}.get(target, 0)
            return True, target
        except SystemExit:  # the login session ends
            limit = FORCE_LOCKED
            raise
        finally:
            if mount or guarded:  # also if a signal came while it was being opened
                try:
                    close_volume(image, limit)
                except Kept:
                    closed()
                    raise
                closed()


def check_bundle(bundle):
    check = ["/usr/bin/codesign", "--verify", "--deep"]
    result = subprocess.run([*check, "--strict", str(bundle)], capture_output=True)
    if result.returncode and b"detritus" in result.stderr:
        # A Finder tag or a custom icon on the app. That is no change to its contents, so check only those.
        result = subprocess.run([*check, str(bundle)], capture_output=True)
    if result.returncode:
        raise Problem("signature", bundle)


@contextlib.contextmanager
def alone():
    """Only one supervisor per person."""
    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def own_folder():
    if PC:
        return PC.secure_folder(ROOT)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid != os.getuid() or ROOT.stat().st_mode & 0o077:
        raise PermissionError(ROOT)


def enter(guard):
    """Take the lock, or say that Studio already runs. A second start on a PC brings the open window to the front."""
    try:
        guard.__enter__()
    except BlockingIOError as exc:
        if PC:
            subprocess.run([str(APP)], env={**os.environ, "CLOUDFREE_FOCUS": "1"}, timeout=30, check=False)
            return False
        raise Problem("running") from exc
    return True


@contextlib.contextmanager
def orderly():
    """Windows and Linux: a closed terminal or the end of the login session still closes the workspace."""
    names = [getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGINT") if PC and hasattr(signal, name)]

    def end(number, _):
        if closing["now"]:
            closing["signal"] = number
            if closing["asking"]:
                raise Interrupted
            return
        for name in names:
            signal.signal(name, lambda *_: None)  # one is enough. Not SIG_IGN, which the programs we start would inherit
        raise SystemExit(128 + number)

    before = {name: signal.signal(name, end) for name in names}
    try:
        yield
    finally:
        for name, handler in before.items():
            signal.signal(name, handler)


# This computer cannot run the mode at all, whatever the person does in this start.
UNAVAILABLE = ("namespace", "appcontainer", "gocryptfs", "bitlocker", "setup", "program", "account", "biometrics")


def main():
    with orderly():
        run()


def run():
    os.umask(0o077)
    if PC and not APP.is_file():
        raise RuntimeError("CLOUDFREE_APP_BINARY")
    if not PC:
        check_bundle(BASE.parents[2])
    try:
        own_folder()
    except PermissionError as exc:
        raise Problem("folder", ROOT) from exc
    guard = PC.lock(ROOT / ".lock") if PC else alone()
    if not enter(guard):
        return
    try:
        saved, image = ROOT / "mode", PC.vault() if PC else ROOT / "Workspace.sparsebundle"
        if PC:
            close_volume(image)  # left open by a crash: only this supervisor holds the lock
        mode, before = saved_mode(saved, image), None
        while mode:
            config = current_policy()
            if config.get("force_enterprise"):
                mode, before = "enterprise", None
            try:
                finished, target = session(mode, config, image, saved)
            except Problem as exc:
                if exc.key == "crashed":
                    if mode == "enterprise":
                        before = None  # the mode did run: only `transition` leads out of it again
                    if ask("crashed", exc.detail) is None:
                        return
                    continue
                stays = not PC or exc.key not in UNAVAILABLE or config.get("force_enterprise")
                if exc.key == "volume" or not before and stays:
                    raise
                notice(exc.key, exc.detail)
                if not before and mode == "offline":  # no way back to a mode that worked: the person chooses
                    mode = ask("choose")
                    continue
                finished, target = False, None
            if not finished:
                if before:
                    mode, before = before, None
                    continue
                # Cancelled at the start. Standard opens only after a clear choice and an administrator's approval,
                # so a forgotten passphrase does not lock the person out of the ordinary workspace.
                answer = None if config.get("force_enterprise") else ask("leave")
                if answer is None:
                    return
                if answer == "standard":
                    mode = transition(mode, "standard", current_policy())
                continue
            before = None
            if not target:
                return
            if target in ("lock", "policy"):
                continue
            if target in ("backup", "restore"):
                if mode == "enterprise" and (target == "restore" or config.get("backup")):
                    copies(target, image, config.get("retention_days", 0))
                continue
            following = transition(mode, target, current_policy())
            before = mode if following != mode else None
            mode = following
    finally:
        guard.__exit__(None, None, None)


if __name__ == "__main__":
    try:
        main()
    except Problem as exc:
        try:
            notice(exc.key, exc.detail)
        except (OSError, RuntimeError):
            dialog(f"{exc.key}: {exc.detail}")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - the last line of defence must say something
        german = os.getenv("LANG", "").startswith("de")
        dialog(("Studio wurde beendet." if german else "Studio stopped.") + f" ({type(exc).__name__}: {str(exc)[:200]})")
        sys.exit(1)
