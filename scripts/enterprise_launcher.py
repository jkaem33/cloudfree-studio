"""Entry point inside the managed macOS bundle. No model or network setup."""

import fcntl
import getpass
import json
import os
import plistlib
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import warnings
from pathlib import Path


def anycase(text):
    """For a regular expression of the sandbox: the disk of a Mac does not tell `.zshenv` from `.ZSHENV`."""
    return "".join(f"[{c.upper()}{c.lower()}]" if c.isalpha() else c for c in text)


def _named(services):
    return " ".join(f'(global-name "{name}")' for name in services)


# System services that would use the network, start a program, attach a disk image or change a setting outside the
# lock for the caller: name resolution, downloads in the background, start items, shortcuts, the helpers of `hdiutil`
# and `diskutil image`, the settings of other programs.
WINDOW_SERVICES = ("com.apple.nsurlsessiond", "com.apple.cfprefsd.agent")  # WebKit ends without the first, tested on macOS 27
SERVICES = ("com.apple.mDNSResponder", "com.apple.dnssd.service", "com.apple.xpc.smd", "com.apple.backgroundtaskmanagement",
            "com.apple.siri.VoiceShortcuts", "com.apple.siri.VoiceShortcuts.xpc",
            "com.apple.system.hdiejectd", "com.apple.system.hdiejectd.xpc", "com.apple.diskimagescontroller")
# The drivers that turn a file or memory into a disk. `file-mount` covers only a mount the program makes itself: an
# attached image is mounted by macOS, outside the lock. Ejecting a volume and `hdiutil info` need none of this.
IMAGE_DRIVERS = ("IOHDIXControllerUserClient", "IOHDIXHDDriveOutKernelUserClient", "DIDeviceCreatorUserClient")
# Folders in ~/Library whose contents macOS or another program starts or loads.
STARTED = ("LaunchAgents", "LaunchDaemons", "Python", "Services", "Scripts", "Application Scripts", "Input Methods",
           "PreferencePanes", "Internet Plug-Ins", "QuickLook", "Spotlight", "Screen Savers", "Automator", "Audio/Plug-Ins",
           "Application Support/com.apple.backgroundtaskmanagementagent")
# The rule for the DNS socket must stand before the localhost rule: after it, it would block localhost as well.
# WebKit stops working without the DNS socket, also for 127.0.0.1. So only the program of the app window
# keeps it (its web view sends everything else to a dead proxy); the server and its tools do not get it.
# The window also keeps its own settings and macOS services of the web view. The app has no hardened runtime, so whoever
# starts its program can load a library into it and would get these exceptions. Therefore nothing in the lock may start
# it: only `sandbox-exec` does, once, from outside.
# The last rules keep the lock from being left later: nothing in it may write where macOS, a shell or Studio itself
# takes programs and settings from. The Studio folder and the models may lie in such a place.
PROFILE = f"""(version 1)
(allow default)
(define window (process-path (param "APP")))
(define (home path) (regex (string-append "^" (regex-quote (param "HOME")) path)))
(define data (require-any (subpath (param "STUDIO")) (subpath (param "MODELS"))))
(deny network-outbound (remote ip "*:*"))
(deny network-outbound (require-all (literal "/private/var/run/mDNSResponder") (require-not window)))
(allow network-outbound (remote ip "localhost:*"))
(deny network-inbound (local ip "*:*"))
(allow network-inbound (local ip "localhost:*"))
(deny network-bind (local ip "*:*"))
(allow network-bind (local ip "localhost:*"))
(deny network-outbound (require-all (remote unix-socket) (require-not window) (require-not data) (require-not (subpath (param "TMP")))))
(deny mach-lookup {_named(SERVICES)})
(deny mach-lookup (require-all (require-not window) (require-any
  {_named(WINDOW_SERVICES)} (xpc-service-name-prefix "com.apple.WebKit."))))
(deny lsopen appleevent-send job-creation file-mount)
(deny iokit-open {" ".join(f'(iokit-user-client-class "{name}")' for name in IMAGE_DRIVERS)})
(deny process-exec* (require-all (literal (param "APP")) (require-not (process-path "/usr/bin/sandbox-exec"))))
(deny file-write* file-link (require-all (require-not data) (require-any
  (subpath "/Applications") (subpath "/opt") (subpath "/usr/local") (home "/{anycase("Applications")}(/|$)")
  (require-all (home "/\\\\.") (require-not (home "/\\\\.({anycase("cache|Trash")})(/|$)"))))))
(deny file-write* file-link
  (subpath (param "BUNDLE")) (subpath (param "STATE")) (home "/{anycase("Library")}/({anycase("|".join(STARTED))})(/|$)"))
(deny file-write* (require-all (require-not window) (home "/{anycase("Library/Preferences")}(/|$)")))
(deny file-write-unlink (path-ancestors (param "BUNDLE")) (path-ancestors (param "STATE")))
"""
HDI = "/usr/bin/hdiutil"
POLICY = Path("/Library/Application Support/Cloudfree Studio/policy.json")
ROOT = Path.home() / "Library/Application Support/Cloudfree Studio Enterprise"
DE = os.getenv("LANG", "").startswith("de")


def locked(app, studio, models, tmp):
    """The start of a command that runs `app` and all its children under PROFILE.

    The sandbox compares real paths. A folder it does not know stops the start: `sandbox-exec` needs every value.
    """
    app, home = Path(app).resolve(), Path.home().resolve()
    # A Studio folder that contains the whole home folder must not open the start files in it.
    studio, models = (tmp if home.is_relative_to(Path(path).resolve()) else path for path in (studio, models))
    values = dict(APP=app, BUNDLE=app.parents[2], HOME=home, STATE=ROOT, STUDIO=studio, MODELS=models, TMP=tmp)
    options = [word for name, path in values.items() for word in ("-D", f"{name}={Path(path).resolve()}")]
    return ["/usr/bin/sandbox-exec", *options, "-p", PROFILE]


def t(en, de):
    return de if DE else en


def retention(path=POLICY):
    for item in [*reversed(path.parents), path]:
        try:
            info = item.lstat()
        except FileNotFoundError:
            return 0
        if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError(item)
    policy = json.loads(path.read_text())
    days = policy.get("retention_days") if isinstance(policy, dict) else None
    if (
        days is None
        or set(policy) != {"retention_days"}
        or type(days) is not int
        or not 0 <= days <= 3650
    ):
        raise ValueError(path)
    return days


def rotate(image, days, trash):
    if image.is_symlink():
        raise PermissionError(image)
    if not image.exists():
        return
    images = plistlib.loads(subprocess.check_output([HDI, "info", "-plist"]))["images"]
    if any(Path(i["image-path"]).resolve() == image.resolve() for i in images):
        raise RuntimeError(
            t("Volume already mounted.", "Volume ist bereits eingebunden.")
        )
    if days and time.time() >= image.stat().st_birthtime + 86400 * days:
        if not trash.is_dir() or trash.is_symlink():
            raise PermissionError(trash)
        image.rename(trash / f"Studio-{uuid.uuid4()}.sparsebundle")
        print(
            t(
                "Expired encrypted workspace moved to Trash.",
                "Abgelaufener verschlüsselter Arbeitsbereich im Papierkorb.",
            )
        )


def attach(image, password):
    if not image.exists():
        subprocess.run(
            [
                HDI,
                "create",
                "-size",
                "160g",
                "-fs",
                "APFS",
                "-volname",
                "Studio Enterprise",
                "-type",
                "SPARSEBUNDLE",
                "-encryption",
                "AES-256",
                "-stdinpass",
                str(image),
            ],
            input=password,
            capture_output=True,
            check=True,
        )
    # The error text is in the language of macOS. Only -verbose adds the number that tells a wrong passphrase (80)
    # from a damaged image. It goes to a file: with -verbose a helper of macOS keeps the stream open, so a pipe
    # would never end.
    with tempfile.TemporaryFile() as errors:
        command = [HDI, "attach", "-verbose", "-owners", "on", "-nobrowse", "-plist", "-stdinpass", str(image)]
        done = subprocess.run(command, input=password, stdout=subprocess.PIPE, stderr=errors)
        errors.seek(0)
        done.stderr = errors.read()
    done.check_returncode()
    data = done.stdout
    entities = plistlib.loads(data)["system-entities"]
    try:
        (mount,) = [Path(i["mount-point"]) for i in entities if "mount-point" in i]
        from studio_server.platform_support import encrypted_image

        if not encrypted_image(mount):
            raise PermissionError(image)
        mount.chmod(0o700)
        if mount.stat().st_uid != os.getuid() or mount.stat().st_mode & 0o077:
            raise PermissionError(mount)
        return mount
    except BaseException:
        subprocess.run([HDI, "detach", entities[0]["dev-entry"]], check=True)
        raise


def run(app, mount):
    tmp = mount / "tmp"
    if tmp.is_symlink():
        raise PermissionError(tmp)
    tmp.mkdir(mode=0o700, exist_ok=True)
    env = {
        k: os.environ[k] for k in ("HOME", "LANG", "USER", "LOGNAME") if k in os.environ
    }
    env.update(
        PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        STUDIO_HOME=str(mount),
        TMPDIR=str(tmp) + "/",
        HF_HOME=str(tmp / "hf"),
        XDG_CACHE_HOME=str(tmp / "cache"),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        STUDIO_ENTERPRISE="1",
    )
    return subprocess.call([*locked(app, mount, mount, tmp), str(app)], env=env, cwd=app.parent)


def main():
    if not sys.stdin.isatty():
        raise RuntimeError(
            t(
                "Use an interactive terminal.",
                "Ein interaktives Terminal ist erforderlich.",
            )
        )
    warnings.simplefilter("error", getpass.GetPassWarning)
    os.umask(0o077)
    root = ROOT
    if root.is_symlink():
        raise PermissionError(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise PermissionError(root)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        image = root / "Workspace.sparsebundle"
        rotate(image, retention(), Path.home() / ".Trash")
        if not image.exists():
            print(
                t(
                    "New workspace. Keep your passphrase safe. Recovery is impossible.",
                    "Neuer Arbeitsbereich. Passphrase sicher aufbewahren. Wiederherstellung ist unmöglich.",
                )
            )
        password = getpass.getpass(t("Passphrase: ", "Passphrase: "))
        if not image.exists() and (
            len(password) < 16
            or password != getpass.getpass(t("Repeat: ", "Wiederholen: "))
        ):
            raise ValueError(
                t(
                    "Use at least 16 characters and repeat exactly.",
                    "Mindestens 16 Zeichen verwenden und exakt wiederholen.",
                )
            )
        mount = attach(image, password.encode())
        del password
        try:
            return run(Path(__file__).resolve().parents[2] / "MacOS/Cloudfree", mount)
        finally:
            subprocess.run([HDI, "detach", str(mount)], check=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
        getpass.GetPassWarning,
        EOFError,
    ) as exc:
        print(
            t(
                "Studio could not start or close safely. Check the passphrase, policy and volume in Disk Utility.",
                "Studio konnte nicht sicher starten oder schließen. Prüfe Passphrase, Richtlinie und Volume im Festplattendienstprogramm.",
            ),
            type(exc).__name__,
            file=sys.stderr,
        )
        raise SystemExit(1) from None
