"""`setup.sh` part 2: install or verify models and engines from the catalog.

    uv run python -m studio_server.model_setup [--models SPEC] [--no-extras] [--verify]
                                               [--accept-licenses] [--list] [--plan]

SPEC: `recommended` (default: what fits this computer, see catalog.recommend),
`minimal` (smallest chat model that runs here), `none` (runtime only; models later in
the app), `all`, or catalog ids separated by commas (`qwen3.5-4b-gguf,realesrgan`).
The engines a model needs are added on their own. Without `--models` a large download is asked about once
on a terminal: nobody gets tens of GB just because they ran the script.

Normal run: files that are present with the right size count as done (like before);
missing files are downloaded (resumable) and verified by sha256. `--verify` downloads
nothing and checks the sha256 of every file of everything installed (fully or in part),
plus the `--models` selection if one is given; it writes nothing.

Licenses that need acceptance (`--list` marks them, `--plan` names them with their link):
asked on a terminal; without one, `--accept-licenses` means the person has read and accepted
every one of the chosen models (an AI agent must ask the person first). Accepted licenses are recorded like in the app.

Exit code: 0 all fine, 1 problems (the messages say what), 2 bad arguments.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import catalog as catalog_mod
from . import engine_files, hardware, platform_support
from .catalog import Entry
from .config import ConfigError, engine_link_name, load_settings, remember_models_drive, top_dir
from . import model_download
from .i18n import msg
from .model_download import (
    Control,
    Dirs,
    DownloadError,
    Installer,
    Interrupted,
    Progress,
    disk_free,
    install_state,
    missing_bytes,
    remaining_bytes,
    now_iso,
    verify_entry,
)
from .preferences import first_language

ASK_FROM = 10**9   # bytes
TTY = sys.stdout.isatty()
B, G, Y, R, N = ("\033[1m", "\033[32m", "\033[33m", "\033[31m", "\033[0m") if TTY else ("",) * 5


def step(text: str) -> None:
    print(f"\n{B}==> {text}{N}", flush=True)


def ok(text: str) -> None:
    print(f"  {G}✓{N} {text}", flush=True)


def note(text: str) -> None:
    print(f"  {Y}!{N} {text}", flush=True)


def fail(text: str) -> None:
    print(f"  {R}✗ {text}{N}", file=sys.stderr, flush=True)


def gb(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


ROLE_LABEL = {
    "chat": "chat", "image": "images", "helper": "helper", "dictation": "dictation",
    "tts": "speech", "asr": "transcript", "video": "video", "lora": "LoRA", "diarization": "speakers",
    "control": "ControlNet", "music": "music", "singing": "singing",
    "embedding": "knowledge", "upscale": "upscaling", "vision": "image analysis", "engine": "engine",
}


def role_label(e: Entry) -> str:
    """The role in the lists. A role without a label shows its id: a list never fails over a word."""
    return ROLE_LABEL.get(e.role, e.role)


class Printer:
    """Progress line: redrawn on a terminal, every 10 % otherwise."""

    def __init__(self) -> None:
        self.last = 0.0
        self.last_decile = -1
        self.t0 = time.monotonic()
        self.b0 = 0

    def __call__(self, p: Progress) -> None:
        now = time.monotonic()
        frac = p.done / p.total if p.total else 1.0
        if TTY:
            if now - self.last < 0.3 and p.done < p.total:
                return
            self.last = now
            dt = max(now - self.t0, 1e-3)
            speed = (p.done - self.b0) / dt if p.phase == "download" else 0
            extra = f"  {speed / 1e6:.0f} MB/s" if speed > 0 else ""
            label = {"check": "checking", "verify": "verifying", "unpack": "unpacking"}.get(p.phase, "downloading")
            print(f"\r    {label} {p.file or ''}  {frac * 100:5.1f}%  {gb(p.done)} / {gb(p.total)}{extra}\033[K",
                  end="", flush=True)
        else:
            decile = int(frac * 10)
            if decile != self.last_decile:
                self.last_decile = decile
                print(f"    {p.phase} {p.file or ''}: {decile * 10}%", flush=True)

    def end(self) -> None:
        if TTY:
            print("\r\033[K", end="", flush=True)


def _ask_license(e: Entry) -> bool:
    lic = e.license
    print(f"\n  {e.name} is under the {lic['name']}:\n    {lic['url']}")
    if not sys.stdin.isatty():
        return False
    try:
        answer = input("  Have you read it and do you accept it? [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes", "j", "ja")


def _ask_download(todo: int, free: int | None) -> bool:
    """Before a large download that nobody asked for by name (`--models`). Without a terminal nobody can answer."""
    if todo < ASK_FROM or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return True
    space = f" ({gb(free)} free on the drive)" if free is not None else ""
    print(f"\n  This downloads {gb(todo)}{space}. The app can also do this later and lets you choose.")
    try:
        answer = input("  Download it now? [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes", "j", "ja")


def main(argv: list[str] | None = None) -> int:
    # Windows consoles (setup.ps1): UTF-8 output, so the check marks and names do not break
    platform_support.ensure_utf8_stdio()
    parser = argparse.ArgumentParser(prog="studio_server.model_setup", description=__doc__.split("\n\n")[0])
    # default: "recommended" for a download; for --verify only what is installed
    parser.add_argument("--models", default=None)
    parser.add_argument("--no-extras", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--accept-licenses", action="store_true")
    parser.add_argument("--list", action="store_true", help="list the catalog for this computer")
    parser.add_argument("--plan", action="store_true", help="show what would be installed, change nothing")
    args = parser.parse_args(argv)

    try:
        cat = catalog_mod.load()
    except catalog_mod.CatalogError as exc:
        fail(f"model catalog broken: {exc}")
        return 1
    hw = hardware.detect()
    plat = catalog_mod.platform_key(hw)
    try:
        settings = load_settings()
    except ConfigError as exc:
        fail(str(exc))
        return 2
    if settings.models_missing:
        fail(f"the drive with the models is not connected: {settings.models_dir}. Connect it and run this again")
        return 1
    home = settings.home
    layout = settings.layout
    dirs = Dirs(settings.models_dir, settings.engine_root, settings.engine_models_dir)

    first = None if args.list or args.plan or args.verify else first_language(settings)
    if first == "de":  # these messages are English, the app is not
        print(f"\n  {msg('settings.first_language', first)}")

    if args.list:
        rec = set(catalog_mod.recommend(cat, hw, "recommended").ids)
        retired_here = False
        for e in cat.entries:
            if not e.supports(plat):
                continue
            state = install_state(e, dirs)[0]
            if e.retired:
                # no longer used: shown only while it is on disk, so the person can remove it
                if state == "missing":
                    continue
                retired_here = True
                print(f"- {e.id:34} {role_label(e):10} {gb(e.size):>9}  no longer used  {state}")
                continue
            fit = (catalog_mod.entry_fit(e, hw) or {}).get("fit") or "-"
            mark = "*" if e.id in rec else " "
            consent = f"  needs consent: {e.license['name']}" if e.license.get("requires_acceptance") else ""
            print(f"{mark} {e.id:34} {role_label(e):10} {gb(e.size):>9}  fit={fit:9} {state}{consent}")
        print("\n* = recommended for this computer")
        if retired_here:
            print("- = no longer used by Studio: move it to the Trash in the app (Models)")
        return 0

    spec = args.models if args.models is not None else ("none" if args.verify else "recommended")
    sel = catalog_mod.select(cat, hw, spec, extras=not args.no_extras)
    if sel.unknown:
        fail(f"unknown model id(s): {', '.join(sel.unknown)} (see --list)")
        return 2
    if sel.unsupported:
        fail(f"not available on {plat}: {', '.join(sel.unsupported)}")
        return 2
    if sel.retired:
        fail(f"no longer used by Studio, so not downloaded: {', '.join(sel.retired)} (see --list)")
        return 2
    entries = list(sel.entries)
    if args.verify:
        # Everything already there is checked as well
        for e in cat.entries:
            if e not in entries and e.supports(plat) and install_state(e, dirs)[0] != "missing":
                entries.append(e)

    ram = f"{hw.ram_bytes / 2**30:.0f} GB" if hw.ram_bytes else "unknown memory"
    what = "installed" if args.verify and args.models is None else spec
    step(f"Models for this computer ({plat}, {ram}): {what}{' without extras' if args.no_extras else ''}")
    if not entries:
        if args.verify:
            note("Nothing installed yet, so there is nothing to verify.")
        else:
            note(f"No models selected. Choose them in the app (Models) or run {platform_support.script_command('setup')} "
                 f"{'-Models' if platform_support.IS_WINDOWS else '--models'} recommended.")
        return 0
    todo_bytes = needed = 0
    for e in entries:
        state = install_state(e, dirs)[0]
        if state != "complete":
            todo_bytes += remaining_bytes(e, dirs)
            needed += missing_bytes(e, dirs)  # with room for unpacking
        print(f"    {e.id:34} {role_label(e):10} {gb(e.size):>9}  {state}")
    if args.plan:
        print(f"\n    still to download: {gb(todo_bytes)}")
        for e in entries:
            if e.license.get("requires_acceptance"):
                limits = " (limits the use, for example commercial use)" if e.license.get("restricted") else ""
                print(f"    needs consent: {e.id}: {e.license['name']}{limits}")
                for url in (e.license["url"], *(m["url"] for m in e.license.get("more", ()))):
                    print(f"      {url}")
        return 0
    if not args.verify:
        free = disk_free(dirs.models_dir if dirs.models_dir.exists() else home)
        if free is not None and needed > free:
            fail(f"not enough space: {gb(needed)} needed, {gb(free)} free on the drive")
            return 1
        if args.models is None and not _ask_download(todo_bytes, free):
            note("Nothing was downloaded. The app recommends models for this computer when you open it (Models).")
            return 0

    errors = 0
    state = None
    if not args.verify:
        from .models import ModelState

        for d in (top_dir(home, "data", layout), top_dir(home, "media", layout)):
            platform_support.create_private_folder(d)
        for d in (dirs.models_dir, settings.engine_models_dir, dirs.engine_root):
            d.mkdir(parents=True, exist_ok=True)
        remember_models_drive(settings)
        state = ModelState(settings.data_path("model_state"))

    for e in entries:
        label = f"{e.name} ({e.variant}; {role_label(e)}, {gb(e.size)})"
        step(label)
        if args.verify:
            results = verify_entry(e, dirs)
            for r in results:
                if r["state"] == "ok":
                    ok(r["path"])
                elif r["state"] == "missing":
                    fail(f"{r['path']} missing or incomplete")
                    errors += 1
                else:
                    fail(f"{r['path']}: wrong checksum")
                    errors += 1
            continue
        if e.license.get("requires_acceptance") and not state.license_accepted(e):
            if install_state(e, dirs)[0] == "complete":
                ok("present (license: " + e.license["name"] + ")")
                continue
            accepted = args.accept_licenses or _ask_license(e)
            if not accepted:
                note(f"skipped: accept the {e.license['name']} in the app (Models) or run setup with --accept-licenses")
                continue
            state.licenses[e.id] = {"license": e.license.get("id"), "accepted_at": now_iso()}
            state.save()
            ok(f"license accepted: {e.license['name']}")
        printer = Printer()
        size_ok = lambda _e, _f, _p: True  # noqa: E731 - like before: present with the right size = done

        def verified(path: Path, digest: str) -> None:
            st = path.stat()
            key = platform_support.path_key(path, home)  # same key as ModelManager.key
            state.verified[key] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sha256": digest, "at": now_iso()}

        installer = Installer(cat, dirs, control=Control(), verified=size_ok, on_verified=verified,
                              on_progress=printer, engine_link=_engine_link(dirs.engine_root, layout),
                              client_factory=model_download.make_client)
        try:
            downloaded = engine_files.install(installer, e)
        except DownloadError as exc:
            printer.end()
            fail(f"{e.id}: {_explain(exc)}")
            errors += 1
            state.save()
            continue
        except Interrupted:
            printer.end()
            fail(f"{e.id}: interrupted")
            errors += 1
            continue
        except OSError as exc:
            printer.end()
            fail(f"{e.id}: {exc}")
            errors += 1
            state.save()
            continue
        except KeyboardInterrupt:
            printer.end()
            state.save()
            fail(f"interrupted: run {platform_support.script_command('setup')} again to resume")
            return 1
        printer.end()
        if e.is_archive:
            state.verified[f"entry:{e.id}"] = {"at": now_iso(), "files": {f.path: f.sha256 for f in e.files}}
        state.save()
        for f in e.files:
            ok(f"{f.path} verified" if f.path in downloaded else f.path)
    if errors:
        return 1
    return 0


def _engine_link(engine_root: Path, layout: str) -> str:
    for name in ("current", "aktuell"):
        if (engine_root / name).is_symlink() or (engine_root / name).exists():
            return name
    return engine_link_name(layout)


def _explain(exc: DownloadError) -> str:
    info = ", ".join(f"{k}={v}" for k, v in exc.info.items())
    text = {
        "checksum": "checksum mismatch (the download was discarded; run setup again later)",
        "network": f"download failed (network); running {platform_support.script_command('setup')} again resumes it",
        "disk_full": "the drive is full",
        "not_writable": "cannot write to the models folder",
        "drive_error": "the drive with the models reports an error",
        "http": "the server answered with an error",
        "host_not_allowed": "address outside the catalog refused",
        "redirect_not_allowed": "redirect outside the catalog refused",
        "unsafe_archive": "unsafe archive refused",
    }.get(exc.code, exc.code)
    return f"{text} ({info})" if info else text


if __name__ == "__main__":
    raise SystemExit(main())
