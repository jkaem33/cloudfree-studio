"""Update path for the image engine: check a new version, release it, switch to it.

Steps for a new draw-things-cli version (e.g. v27.0101.0):

1. Put the program at `<STUDIO_HOME>/engine/v27.0101.0/draw-things-cli`.
2. `scripts/verify-engine.sh v27.0101.0` renders the draft with Studio's own
   recipe (seed 42, 1216 × 896, prompt from `engine/referenz/prompt.txt`) and
   compares it pixel by pixel with `engine/referenz/entwurf-s42.png`.
   With `--final` it also renders the final (~4 min) against `final-s42.png`.
3. Result: "identical", "within noise" (at most 2/255 in at most 0.5 % of the
   pixels; two runs of the same version differ that much in the lab) or
   "different" (with PSNR and share of changed pixels).
4. `--release` (`--freigeben`) records the checksum in `engine/freigaben.json` and
   points the symlink `engine/current` (legacy: `engine/aktuell`) at the new
   version, but only if nothing was "different" (or with `--force`). Restart
   Studio afterwards. Going back works the same way:
   `scripts/verify-engine.sh v26.1128.0 --release`.

Before every render the lock from operations applies: if Studio runs (port 8790),
Qwen must be unloaded and no image job may run or wait; also at least 11 GB of
memory must be free. Otherwise the script stops (exit 3). If Studio answers
unclearly (HTTP error, timeout, no JSON), that counts as busy: only "connection
refused" means "Studio is not running".

During the check `engine/.pruefung.lock` holds the script's PID. Studio then
starts no image job (pause "engine check") and no chat; the lock is checked again
before every preset. A report goes to `engine/referenz/pruefungen/`.

Messages follow the stored language setting of STUDIO_HOME (English by default).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from . import i18n
from .engine import (
    ENGINE_BINARY_NAME,
    ENGINE_RELEASES_FILE,
    ENGINE_VERSION,
    DrawThingsEngine,
    EngineError,
    current_link,
    read_releases,
    resolve_engine,
)
from .config import DATA_NAMES, DEFAULT_HOME, ENGINE_MODELS_SUBDIR, detect_layout, top_dir
from .operations import ENGINE_CHECK_LOCK, read_engine_check_lock
from .i18n import msg
from .integrity import sha256_file

i18n.register({
    "enginecheck.verdict.bitgleich": {"en": "identical", "de": "bitgleich"},
    "enginecheck.verdict.rauschen": {"en": "within noise", "de": "im Rauschen"},
    "enginecheck.verdict.abweichend": {"en": "different", "de": "abweichend"},
    "enginecheck.busy.http": {
        "en": "Cloudfree Studio answers on port {port} with HTTP {code}; its state is unclear.",
        "de": "Cloudfree Studio antwortet auf Port {port} mit HTTP {code}; sein Zustand ist unklar.",
    },
    "enginecheck.busy.unclear": {
        "en": "Cloudfree Studio does not answer clearly on port {port} ({error}).",
        "de": "Cloudfree Studio antwortet auf Port {port} nicht eindeutig ({error}).",
    },
    "enginecheck.busy.foreign": {
        "en": "Something that is not Cloudfree Studio answers on port {port}.",
        "de": "Auf Port {port} antwortet etwas, das nicht Cloudfree Studio ist.",
    },
    "enginecheck.busy.qwen_loaded": {
        "en": "Qwen is loaded in Cloudfree Studio. Unload it first (model pill → Unload now).",
        "de": "Qwen ist in Cloudfree Studio geladen. Erst entladen (Modell-Pille → Jetzt entladen).",
    },
    "enginecheck.busy.jobs": {
        "en": "Image jobs are running or waiting in Cloudfree Studio.",
        "de": "In Cloudfree Studio laufen oder warten Bildaufträge.",
    },
    "enginecheck.busy.working": {
        "en": "Cloudfree Studio is working right now (chat or image). Please wait until it is finished.",
        "de": "Cloudfree Studio arbeitet gerade (Chat oder Bild). Bitte warten, bis es fertig ist.",
    },
    "enginecheck.other_check": {
        "en": "Not now: another engine check is already running (PID {pid}).",
        "de": "Nicht jetzt: Eine andere Engine-Prüfung läuft schon (PID {pid}).",
    },
    "enginecheck.bad_version": {"en": "Invalid version name.", "de": "Ungültiger Versionsname."},
    "enginecheck.binary_missing": {
        "en": "Program is missing or not executable: {path}",
        "de": "Programm fehlt oder ist nicht ausführbar: {path}",
    },
    "enginecheck.prompt_missing": {"en": "Reference prompt is missing: {path}", "de": "Referenz-Prompt fehlt: {path}"},
    "enginecheck.reference_and_release": {
        "en": "--make-reference and --release together only work for the version that is already released "
              "({version}). Check the new version against the old reference first.",
        "de": "--referenz-anlegen und --freigeben zusammen gehen nur für die schon freigegebene Version "
              "({version}). Erst die neue Version gegen die alte Referenz prüfen.",
    },
    "enginecheck.sha": {"en": "Image engine {version}: sha256 {sha}", "de": "Bild-Engine {version}: sha256 {sha}"},
    "enginecheck.not_now": {"en": "Not now: {reason}", "de": "Nicht jetzt: {reason}"},
    "enginecheck.low_memory": {
        "en": "Not now: only {free} GB of memory free, at least {needed} GB needed.",
        "de": "Nicht jetzt: nur {free} GB Arbeitsspeicher frei, mindestens {needed} GB nötig.",
    },
    "enginecheck.locked": {
        "en": "During the check Cloudfree Studio starts no image jobs and no chat.",
        "de": "Während der Prüfung startet Cloudfree Studio keine Bildaufträge und keinen Chat.",
    },
    "enginecheck.rendering": {
        "en": "Rendering {preset} (seed {seed}, {width} × {height}) …",
        "de": "Rechne {preset} (Seed {seed}, {width} × {height}) …",
    },
    "enginecheck.render_failed": {
        "en": "Rendering with {version} failed: {error}",
        "de": "Rechnen mit {version} ist fehlgeschlagen: {error}",
    },
    "enginecheck.reference_made": {
        "en": "  Reference created: {name} ({seconds} s)",
        "de": "  Referenz angelegt: {name} ({seconds} s)",
    },
    "enginecheck.reference_missing": {
        "en": "Reference image is missing: {path}. Create it first with --make-reference.",
        "de": "Referenzbild fehlt: {path}. Erst mit --referenz-anlegen erzeugen.",
    },
    "enginecheck.detail": {
        "en": ", {percent} % of the pixels, at most {max}/255",
        "de": ", {percent} % der Pixel, höchstens {max}/255",
    },
    "enginecheck.result_line": {"en": "  {preset}: {verdict}{detail} ({seconds} s)", "de": "  {preset}: {verdict}{detail} ({seconds} s)"},
    "enginecheck.kept": {"en": "  Different image to look at: {path}", "de": "  Abweichendes Bild zum Ansehen: {path}"},
    "enginecheck.not_released": {
        "en": "Not released: the image differs. --force releases it anyway.",
        "de": "Nicht freigegeben: Das Bild weicht ab. Mit --trotzdem lässt es sich erzwingen.",
    },
    "enginecheck.released": {
        "en": "Released: engine/{link} now points to {version}. Restart Cloudfree Studio (./start.sh).",
        "de": "Freigegeben: engine/{link} zeigt jetzt auf {version}. Cloudfree Studio neu starten (./start.sh).",
    },
    "enginecheck.not_symlink": {
        "en": "{path} is not a symlink; please check it by hand.",
        "de": "{path} ist kein Symlink; bitte von Hand prüfen.",
    },
    "enginecheck.error": {"en": "Error: {error}", "de": "Fehler: {error}"},
    "enginecheck.result_ok": {"en": "Result: OK", "de": "Ergebnis: in Ordnung"},
    "enginecheck.result_different": {"en": "Result: different", "de": "Ergebnis: abweichend"},
})

REFERENCE_DIR = "referenz"
PROMPT_FILE = "prompt.txt"
SEED = 42
WIDTH, HEIGHT = 1216, 896
NOISE_MAX_DIFF = 2
NOISE_MAX_FRACTION = 0.005
MIN_FREE_GB = 11.0

# Verdict codes stay German (they are stored in engine/freigaben.json); verdict_text() translates
VERDICT_TEXT = {"bitgleich": "bitgleich", "rauschen": "im Rauschen", "abweichend": "abweichend"}


def verdict_text(verdict: str) -> str:
    return msg("enginecheck.verdict." + verdict)


class CheckError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


# ---- Comparison ---------------------------------------------------------------------
def compare_images(a: Path, b: Path) -> dict[str, Any]:
    """Pixel comparison in RGB: identical, share of changed pixels, largest difference, PSNR."""
    from PIL import Image, ImageChops

    with Image.open(a) as ia, Image.open(b) as ib:
        ra, rb = ia.convert("RGB"), ib.convert("RGB")
        if ra.size != rb.size:
            return {"verdict": "abweichend", "identical": False, "size_a": ra.size, "size_b": rb.size,
                    "changed_fraction": 1.0, "max_diff": 255, "psnr": 0.0}
        diff = ImageChops.difference(ra, rb)
        r, g, b = diff.split()
        # Largest difference per pixel over all channels (an L conversion would swallow 1/255)
        per_pixel = ImageChops.lighter(ImageChops.lighter(r, g), b)
        total = ra.size[0] * ra.size[1]
        changed = total - per_pixel.histogram()[0]
        extrema = diff.getextrema()
        max_diff = max(hi for _lo, hi in extrema)
        # Mean squared difference over all channels
        sq = 0
        for band in diff.split():
            h = band.histogram()
            sq += sum(count * (value**2) for value, count in enumerate(h))
        mse = sq / (total * 3)
        psnr = math.inf if mse == 0 else 10 * math.log10(255**2 / mse)
    fraction = changed / total if total else 0.0
    if max_diff == 0:
        verdict = "bitgleich"
    elif max_diff <= NOISE_MAX_DIFF and fraction <= NOISE_MAX_FRACTION:
        verdict = "rauschen"
    else:
        verdict = "abweichend"
    return {
        "verdict": verdict,
        "identical": max_diff == 0,
        "changed_fraction": round(fraction, 6),
        "max_diff": int(max_diff),
        "psnr": None if math.isinf(psnr) else round(psnr, 1),
    }


# ---- Lock (as in the lab) ---------------------------------------------------------------
def _refused(exc: BaseException) -> bool:
    """Only "connection refused" means for sure: nothing listens on the port."""
    if isinstance(exc, ConnectionRefusedError):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, ConnectionRefusedError)


def studio_busy(port: int, timeout: float = 3.0) -> str | None:
    """Does Studio run and render, or has it loaded Qwen? Then the reason, else None.

    Fail closed: every unclear answer (HTTP error, timeout, abort, no JSON) counts
    as "busy". None only when the connection is refused.
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as res:  # noqa: S310 - loopback only
            raw = res.read()
    except urllib.error.HTTPError as exc:
        return msg("enginecheck.busy.http", port=str(port), code=str(exc.code))
    except OSError as exc:  # URLError, timeout, connection reset
        if _refused(exc):
            return None  # Studio is not running
        return msg("enginecheck.busy.unclear", port=str(port), error=type(exc).__name__)
    try:
        status = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        status = None
    if not isinstance(status, dict):
        return msg("enginecheck.busy.foreign", port=str(port))
    llm = (status.get("llm") or {}).get("state")
    queue = status.get("queue") or {}
    workbench = status.get("workbench")
    if llm != "unloaded":
        return msg("enginecheck.busy.qwen_loaded")
    if queue.get("running") or queue.get("waiting"):
        return msg("enginecheck.busy.jobs")
    if workbench not in (None, "frei"):
        return msg("enginecheck.busy.working")
    return None


@contextmanager
def check_lock(root: Path) -> Iterator[Path]:
    """engine/.pruefung.lock with our own PID; meanwhile Studio starts nothing on the GPU."""
    lock = root / ENGINE_CHECK_LOCK
    other = read_engine_check_lock(lock)
    if other is not None and other != os.getpid():
        raise CheckError(msg("enginecheck.other_check", pid=str(other)), code=3)
    tmp = root / f"{ENGINE_CHECK_LOCK}.{os.getpid()}.tmp"
    tmp.write_text(f"{os.getpid()}\n", encoding="utf-8")
    os.replace(tmp, lock)
    try:
        yield lock
    finally:
        try:
            if read_engine_check_lock(lock) == os.getpid():
                lock.unlink()
        except OSError:
            pass


def free_memory_gb() -> float | None:
    from .operations import GB, read_memory

    avail = read_memory().get("available")
    return None if avail is None else avail / GB


# ---- Render ----------------------------------------------------------------------------
def render(
    *,
    binary: Path,
    models_dir: Path,
    preset: str,
    prompt: str,
    out: Path,
    engine_factory: Callable[..., DrawThingsEngine] | None = None,
) -> float:
    """Render one image with Studio's recipe (same argv as a job). Returns seconds."""
    factory = engine_factory or DrawThingsEngine
    with tempfile.TemporaryDirectory(prefix="engine-pruefung-") as tmp:
        engine = factory(binary=binary, models_dir=models_dir, work_dir=Path(tmp) / "arbeit", expected_sha256=None)

        async def go():
            return await engine.generate(preset=preset, prompt=prompt, negative_prompt="",
                                         width=WIDTH, height=HEIGHT, seed=SEED)

        result = asyncio.run(go())
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(result.path, out)
        finally:
            engine.discard(result)
        return result.seconds


# ---- Run ------------------------------------------------------------------------------
def run_check(
    *,
    home: Path,
    version: str | None,
    presets: list[str],
    release: bool = False,
    force: bool = False,
    make_reference: bool = False,
    studio_port: int = 8790,
    min_free_gb: float = MIN_FREE_GB,
    models_dir: Path | None = None,
    engine_factory: Callable[..., DrawThingsEngine] | None = None,
    say: Callable[[str], None] = print,
    now: Callable[[], datetime] = datetime.now,
) -> dict[str, Any]:
    root = Path(home).expanduser() / "engine"
    current = resolve_engine(root)
    version = version or current.version
    if "/" in version or version.startswith("."):
        raise CheckError(msg("enginecheck.bad_version"))
    binary = root / version / ENGINE_BINARY_NAME
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise CheckError(msg("enginecheck.binary_missing", path=binary))
    refdir = root / REFERENCE_DIR
    prompt_path = refdir / PROMPT_FILE
    if not prompt_path.is_file():
        raise CheckError(msg("enginecheck.prompt_missing", path=prompt_path))
    prompt = prompt_path.read_text(encoding="utf-8").strip()
    models = models_dir or (top_dir(Path(home), "models") / ENGINE_MODELS_SUBDIR)

    if make_reference and release and not (version == current.version and current.released):
        # Otherwise an unchecked version would become its own reference and be released at once
        raise CheckError(msg("enginecheck.reference_and_release", version=current.version), code=2)

    sha = sha256_file(binary)
    say(msg("enginecheck.sha", version=version, sha=sha))

    def gate() -> None:
        busy = studio_busy(studio_port)
        if busy:
            raise CheckError(msg("enginecheck.not_now", reason=busy), code=3)
        if min_free_gb > 0:
            free = free_memory_gb()
            if free is not None and free < min_free_gb:
                raise CheckError(
                    msg("enginecheck.low_memory", free=i18n.fmt_decimal(free, 1), needed=f"{min_free_gb:.0f}"),
                    code=3,
                )

    with check_lock(root):
        # Lock first, then ask Studio: so Studio cannot start a job between the question and
        # the render (it checks the lock before every engine start).
        say(msg("enginecheck.locked"))
        return _run_presets(
            root=root, refdir=refdir, version=version, binary=binary, models=models, prompt=prompt,
            presets=presets, sha=sha, gate=gate, release=release, force=force,
            make_reference=make_reference, engine_factory=engine_factory, say=say, now=now,
        )


def _run_presets(
    *,
    root: Path,
    refdir: Path,
    version: str,
    binary: Path,
    models: Path,
    prompt: str,
    presets: list[str],
    sha: str,
    gate: Callable[[], None],
    release: bool,
    force: bool,
    make_reference: bool,
    engine_factory: Callable[..., DrawThingsEngine] | None,
    say: Callable[[str], None],
    now: Callable[[], datetime],
) -> dict[str, Any]:
    stamp = now().strftime("%Y%m%d-%H%M%S")
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="engine-pruefung-bilder-") as tmp:
        for preset in presets:
            gate()  # again before every preset: Studio idle, enough memory
            ref = refdir / f"{preset}-s{SEED}.png"
            out = Path(tmp) / f"{preset}-{version}.png"
            say(msg("enginecheck.rendering", preset=preset, seed=str(SEED), width=str(WIDTH), height=str(HEIGHT)))
            try:
                seconds = render(binary=binary, models_dir=models, preset=preset, prompt=prompt, out=out,
                                 engine_factory=engine_factory)
            except EngineError as exc:
                raise CheckError(msg("enginecheck.render_failed", version=version, error=exc), code=2) from exc
            if make_reference:
                if ref.exists():
                    old = refdir / "alt" / f"{preset}-s{SEED}.{stamp}.png"
                    old.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(ref, old)
                shutil.copyfile(out, ref)
                results[preset] = {"verdict": "referenz", "seconds": round(seconds, 1)}
                say(msg("enginecheck.reference_made", name=ref.name, seconds=f"{seconds:.0f}"))
                continue
            if not ref.is_file():
                raise CheckError(msg("enginecheck.reference_missing", path=ref))
            cmp = compare_images(ref, out)
            cmp["seconds"] = round(seconds, 1)
            results[preset] = cmp
            detail = "" if cmp["identical"] else (
                msg("enginecheck.detail", percent=i18n.fmt_decimal(cmp["changed_fraction"] * 100, 2),
                    max=str(cmp["max_diff"]))
                + (f", PSNR {cmp['psnr']} dB" if cmp["psnr"] is not None else "")
            )
            say(msg("enginecheck.result_line", preset=preset, verdict=verdict_text(cmp["verdict"]), detail=detail,
                    seconds=f"{seconds:.0f}"))
            if cmp["verdict"] == "abweichend":
                keep = refdir / "pruefungen" / f"{preset}-{version}-{stamp}.png"
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(out, keep)
                say(msg("enginecheck.kept", path=keep))

    report = {
        "version": version,
        "sha256": sha,
        "at": now().isoformat(timespec="seconds"),
        "results": results,
    }
    ok = all(r.get("verdict") in ("bitgleich", "rauschen", "referenz") for r in results.values())
    report["ok"] = ok
    (refdir / "pruefungen").mkdir(parents=True, exist_ok=True)
    (refdir / "pruefungen" / f"{version}-{stamp}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if release:
        if not ok and not force:
            raise CheckError(msg("enginecheck.not_released"), code=2)
        releases = read_releases(root)
        releases[version] = {"sha256": sha, "geprueft_am": report["at"],
                             "ergebnis": {k: v.get("verdict") for k, v in results.items()}}
        tmp_file = root / f".{ENGINE_RELEASES_FILE}.tmp"
        tmp_file.write_text(json.dumps(releases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_file, root / ENGINE_RELEASES_FILE)
        switch_current(root, version)
        report["released"] = True
        say(msg("enginecheck.released", link=current_link(root).name, version=version))
    return report


def switch_current(root: Path, version: str) -> None:
    """Point engine/current (legacy: engine/aktuell) at engine/<version> atomically (relative symlink)."""
    link = current_link(root)
    if link.exists() and not link.is_symlink():
        raise CheckError(msg("enginecheck.not_symlink", path=link))
    tmp = root / f".{link.name}.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(version, tmp)
    os.replace(tmp, link)


def stored_language(home: Path) -> str:
    """The language setting of this STUDIO_HOME (for the command-line output), else English."""
    from .preferences import read_language

    home = Path(home).expanduser()
    layout = detect_layout(home)
    names = DATA_NAMES["settings"]
    return read_language(top_dir(home, "data", layout) / (names[0] if layout == "legacy" else names[1]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verify-engine",
        description="Check a new version of the image engine against the reference images (seed 42).",
    )
    parser.add_argument("version", nargs="?",
                        help=f"folder below engine/ (default: the current one, else {ENGINE_VERSION})")
    parser.add_argument("--final", action="store_true", help="also check the final (~4 min)")
    parser.add_argument("--final-only", "--nur-final", dest="nur_final", action="store_true",
                        help="check only the final")
    parser.add_argument("--release", "--freigeben", dest="freigeben", action="store_true",
                        help="on success release it and switch engine/current")
    parser.add_argument("--force", "--trotzdem", dest="trotzdem", action="store_true",
                        help="release even if the image differs")
    parser.add_argument("--make-reference", "--referenz-anlegen", dest="referenz_anlegen", action="store_true",
                        help="create the reference images anew with this version")
    parser.add_argument("--home", default=os.environ.get("STUDIO_HOME", DEFAULT_HOME))
    parser.add_argument("--studio-port", type=int, default=int(os.environ.get("STUDIO_PORT", "8790")))
    args = parser.parse_args(argv)
    lang = stored_language(Path(args.home))
    i18n.set_fallback(lambda: lang)
    presets = ["final"] if args.nur_final else (["entwurf", "final"] if args.final else ["entwurf"])
    try:
        report = run_check(
            home=Path(args.home), version=args.version, presets=presets, release=args.freigeben,
            force=args.trotzdem, make_reference=args.referenz_anlegen, studio_port=args.studio_port,
        )
    except CheckError as exc:
        print(msg("enginecheck.error", error=exc), file=sys.stderr)
        return exc.code
    print(msg("enginecheck.result_ok" if report["ok"] else "enginecheck.result_different"))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
