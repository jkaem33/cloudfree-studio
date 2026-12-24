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

# The rule for the DNS socket must stand before the localhost rule: after it, it would block localhost as well.
# WebKit stops working without the DNS socket, also for 127.0.0.1. So only the program of the app window
# keeps it (its web view sends everything else to a dead proxy); the server and its tools do not get it.
PROFILE = """(version 1)
(allow default)
(deny network-outbound (remote ip "*:*"))
(deny network-outbound (require-all (literal "/private/var/run/mDNSResponder") (require-not (process-path (param "APP")))))
(allow network-outbound (remote ip "localhost:*"))
(deny network-inbound (local ip "*:*"))
(allow network-inbound (local ip "localhost:*"))
(deny network-bind (local ip "*:*"))
(allow network-bind (local ip "localhost:*"))
(deny mach-lookup (global-name "com.apple.mDNSResponder"))
"""
HDI = "/usr/bin/hdiutil"
POLICY = Path("/Library/Application Support/Cloudfree Studio/policy.json")
DE = os.getenv("LANG", "").startswith("de")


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
    return subprocess.call(
        ["/usr/bin/sandbox-exec", "-D", f"APP={app.resolve()}", "-p", PROFILE, str(app)], env=env, cwd=app.parent
    )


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
    root = Path.home() / "Library/Application Support/Cloudfree Studio Enterprise"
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
