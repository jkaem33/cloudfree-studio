"""Update-Weg für die Bild-Engine: neue Version prüfen, freigeben, umschalten.

Ablauf für eine neue draw-things-cli-Version (z. B. v27.0101.0):

1. Programm nach `~/Projekte/studio/engine/v27.0101.0/draw-things-cli` legen.
2. `scripts/engine-pruefen.sh v27.0101.0` rechnet mit Studios eigenem Rezept
   den Entwurf (Seed 42, 1216 × 896, Prompt aus `engine/referenz/prompt.txt`)
   und vergleicht ihn Pixel für Pixel mit `engine/referenz/entwurf-s42.png`.
   Mit `--final` zusätzlich das Final (~4 min) gegen `final-s42.png`.
3. Ergebnis: „bitgleich“, „im Rauschen“ (höchstens 2/255 in höchstens 0,5 % der
   Pixel; zwei Läufe derselben Version weichen laut Labor so weit ab) oder
   „abweichend“ (mit PSNR und Anteil geänderter Pixel).
4. `--freigeben` trägt die Prüfsumme in `engine/freigaben.json` ein und biegt
   den Symlink `engine/aktuell` auf die neue Version um, aber nur, wenn nichts
   „abweichend“ war (oder mit `--trotzdem`). Danach Studio neu starten.
   Zurück geht es genauso: `scripts/engine-pruefen.sh v26.1128.0 --freigeben`.

Vor jedem Render gilt die Sperre aus dem Betrieb: Läuft Studio (Port 8790),
muss Qwen entladen sein und kein Bildauftrag laufen oder warten; außerdem müssen
mindestens 11 GB Arbeitsspeicher frei sein. Sonst bricht das Skript ab (Exit 3).
Antwortet Studio unklar (HTTP-Fehler, Zeitüberschreitung, kein JSON), gilt das
als belegt: Nur „Verbindung abgelehnt“ heißt „Studio läuft nicht“.

Während der Prüfung liegt `engine/.pruefung.lock` mit der PID des Skripts. Studio
startet dann keinen Bildauftrag (Pause „Engine-Prüfung“) und keinen Chat; die
Sperre wird vor jedem Preset neu geprüft. Ein Bericht landet in
`engine/referenz/pruefungen/`.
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

from .engine import (
    ENGINE_BINARY_NAME,
    ENGINE_CURRENT_LINK,
    ENGINE_RELEASES_FILE,
    ENGINE_VERSION,
    DrawThingsEngine,
    EngineError,
    read_releases,
    resolve_engine,
)
from .betrieb import ENGINE_CHECK_LOCK, read_engine_check_lock
from .integrity import sha256_file

REFERENCE_DIR = "referenz"
PROMPT_FILE = "prompt.txt"
SEED = 42
WIDTH, HEIGHT = 1216, 896
NOISE_MAX_DIFF = 2
NOISE_MAX_FRACTION = 0.005
MIN_FREE_GB = 11.0

VERDICT_TEXT = {"bitgleich": "bitgleich", "rauschen": "im Rauschen", "abweichend": "abweichend"}


class CheckError(Exception):
    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


# ---- Vergleich ---------------------------------------------------------------------
def compare_images(a: Path, b: Path) -> dict[str, Any]:
    """Pixelvergleich in RGB: identisch, Anteil geänderter Pixel, größte Abweichung, PSNR."""
    from PIL import Image, ImageChops

    with Image.open(a) as ia, Image.open(b) as ib:
        ra, rb = ia.convert("RGB"), ib.convert("RGB")
        if ra.size != rb.size:
            return {"verdict": "abweichend", "identical": False, "size_a": ra.size, "size_b": rb.size,
                    "changed_fraction": 1.0, "max_diff": 255, "psnr": 0.0}
        diff = ImageChops.difference(ra, rb)
        r, g, b = diff.split()
        # größte Abweichung je Pixel über alle Kanäle (L-Umwandlung würde 1/255 verschlucken)
        per_pixel = ImageChops.lighter(ImageChops.lighter(r, g), b)
        total = ra.size[0] * ra.size[1]
        changed = total - per_pixel.histogram()[0]
        extrema = diff.getextrema()
        max_diff = max(hi for _lo, hi in extrema)
        # Mittlere quadratische Abweichung über alle Kanäle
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


# ---- Sperre (wie im Labor) -------------------------------------------------------------
def _refused(exc: BaseException) -> bool:
    """Nur „Verbindung abgelehnt“ heißt sicher: Auf dem Port lauscht nichts."""
    if isinstance(exc, ConnectionRefusedError):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, ConnectionRefusedError)


def studio_busy(port: int, timeout: float = 3.0) -> str | None:
    """Läuft Studio und rechnet oder hat Qwen geladen? Dann Grund, sonst None.

    Fail closed: Jede unklare Antwort (HTTP-Fehler, Zeitüberschreitung, Abbruch,
    kein JSON) gilt als „belegt“. None nur, wenn die Verbindung abgelehnt wird.
    """
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as res:  # noqa: S310 - nur Loopback
            raw = res.read()
    except urllib.error.HTTPError as exc:
        return f"Cloudfree Studio antwortet auf Port {port} mit HTTP {exc.code}; sein Zustand ist unklar."
    except OSError as exc:  # URLError, Zeitüberschreitung, Verbindungsabbruch
        if _refused(exc):
            return None  # Studio läuft nicht
        return f"Cloudfree Studio antwortet auf Port {port} nicht eindeutig ({type(exc).__name__})."
    try:
        status = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        status = None
    if not isinstance(status, dict):
        return f"Auf Port {port} antwortet etwas, das nicht Cloudfree Studio ist."
    llm = (status.get("llm") or {}).get("state")
    queue = status.get("queue") or {}
    workbench = status.get("workbench")
    if llm != "unloaded":
        return "Qwen ist in Cloudfree Studio geladen. Erst entladen (Modell-Pille → Jetzt entladen)."
    if queue.get("running") or queue.get("waiting"):
        return "In Cloudfree Studio laufen oder warten Bildaufträge."
    if workbench not in (None, "frei"):
        return "Cloudfree Studio arbeitet gerade (Chat oder Bild). Bitte warten, bis es fertig ist."
    return None


@contextmanager
def check_lock(root: Path) -> Iterator[Path]:
    """engine/.pruefung.lock mit der eigenen PID; Studio startet solange nichts auf der GPU."""
    lock = root / ENGINE_CHECK_LOCK
    other = read_engine_check_lock(lock)
    if other is not None and other != os.getpid():
        raise CheckError(f"Nicht jetzt: Eine andere Engine-Prüfung läuft schon (PID {other}).", code=3)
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
    from .betrieb import GB, read_memory

    avail = read_memory().get("available")
    return None if avail is None else avail / GB


# ---- Rendern --------------------------------------------------------------------------
def render(
    *,
    binary: Path,
    models_dir: Path,
    preset: str,
    prompt: str,
    out: Path,
    engine_factory: Callable[..., DrawThingsEngine] | None = None,
) -> float:
    """Ein Bild mit Studios Rezept rechnen (gleiche argv wie ein Auftrag). Gibt Sekunden zurück."""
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


# ---- Ablauf ---------------------------------------------------------------------------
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
        raise CheckError("Ungültiger Versionsname.")
    binary = root / version / ENGINE_BINARY_NAME
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise CheckError(f"Programm fehlt oder ist nicht ausführbar: {binary}")
    refdir = root / REFERENCE_DIR
    prompt_path = refdir / PROMPT_FILE
    if not prompt_path.is_file():
        raise CheckError(f"Referenz-Prompt fehlt: {prompt_path}")
    prompt = prompt_path.read_text(encoding="utf-8").strip()
    models = models_dir or (Path(home).expanduser() / "modelle" / "drawthings")

    if make_reference and release and not (version == current.version and current.released):
        # Sonst würde eine ungeprüfte Version ihre eigene Referenz und gleich freigegeben
        raise CheckError(
            "--referenz-anlegen und --freigeben zusammen gehen nur für die schon freigegebene Version "
            f"({current.version}). Erst die neue Version gegen die alte Referenz prüfen.",
            code=2,
        )

    sha = sha256_file(binary)
    say(f"Bild-Engine {version}: sha256 {sha}")

    def gate() -> None:
        busy = studio_busy(studio_port)
        if busy:
            raise CheckError(f"Nicht jetzt: {busy}", code=3)
        if min_free_gb > 0:
            free = free_memory_gb()
            if free is not None and free < min_free_gb:
                raise CheckError(
                    f"Nicht jetzt: nur {free:.1f} GB Arbeitsspeicher frei, mindestens {min_free_gb:.0f} GB nötig.".replace(".", ",", 1),
                    code=3,
                )

    with check_lock(root):
        # Erst die Sperre, dann Studio fragen: So kann Studio zwischen Frage und Render
        # keinen Auftrag mehr beginnen (es prüft die Sperre vor jedem Engine-Start).
        say("Während der Prüfung startet Cloudfree Studio keine Bildaufträge und keinen Chat.")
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
            gate()  # vor jedem Preset neu: Studio frei, genug Arbeitsspeicher
            ref = refdir / f"{preset}-s{SEED}.png"
            out = Path(tmp) / f"{preset}-{version}.png"
            say(f"Rechne {preset} (Seed {SEED}, {WIDTH} × {HEIGHT}) …")
            try:
                seconds = render(binary=binary, models_dir=models, preset=preset, prompt=prompt, out=out,
                                 engine_factory=engine_factory)
            except EngineError as exc:
                raise CheckError(f"Rechnen mit {version} ist fehlgeschlagen: {exc}", code=2) from exc
            if make_reference:
                if ref.exists():
                    old = refdir / "alt" / f"{preset}-s{SEED}.{stamp}.png"
                    old.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(ref, old)
                shutil.copyfile(out, ref)
                results[preset] = {"verdict": "referenz", "seconds": round(seconds, 1)}
                say(f"  Referenz angelegt: {ref.name} ({seconds:.0f} s)")
                continue
            if not ref.is_file():
                raise CheckError(f"Referenzbild fehlt: {ref}. Erst mit --referenz-anlegen erzeugen.")
            cmp = compare_images(ref, out)
            cmp["seconds"] = round(seconds, 1)
            results[preset] = cmp
            detail = "" if cmp["identical"] else (
                f", {cmp['changed_fraction'] * 100:.2f} % der Pixel, höchstens {cmp['max_diff']}/255"
                + (f", PSNR {cmp['psnr']} dB" if cmp["psnr"] is not None else "")
            )
            say(f"  {preset}: {VERDICT_TEXT[cmp['verdict']]}{detail} ({seconds:.0f} s)")
            if cmp["verdict"] == "abweichend":
                keep = refdir / "pruefungen" / f"{preset}-{version}-{stamp}.png"
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(out, keep)
                say(f"  Abweichendes Bild zum Ansehen: {keep}")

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
            raise CheckError("Nicht freigegeben: Das Bild weicht ab. Mit --trotzdem lässt es sich erzwingen.", code=2)
        releases = read_releases(root)
        releases[version] = {"sha256": sha, "geprueft_am": report["at"],
                             "ergebnis": {k: v.get("verdict") for k, v in results.items()}}
        tmp_file = root / f".{ENGINE_RELEASES_FILE}.tmp"
        tmp_file.write_text(json.dumps(releases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_file, root / ENGINE_RELEASES_FILE)
        switch_current(root, version)
        report["released"] = True
        say(f"Freigegeben: engine/{ENGINE_CURRENT_LINK} zeigt jetzt auf {version}. Cloudfree Studio neu starten (./start.sh).")
    return report


def switch_current(root: Path, version: str) -> None:
    """engine/aktuell atomar auf engine/<version> umbiegen (relativer Symlink)."""
    link = root / ENGINE_CURRENT_LINK
    if link.exists() and not link.is_symlink():
        raise CheckError(f"{link} ist kein Symlink; bitte von Hand prüfen.")
    tmp = root / f".{ENGINE_CURRENT_LINK}.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(version, tmp)
    os.replace(tmp, link)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="engine-pruefen",
        description="Neue Version der Bild-Engine gegen die Referenzbilder (Seed 42) prüfen.",
    )
    parser.add_argument("version", nargs="?", help=f"Ordner unter engine/ (Standard: aktuelle, sonst {ENGINE_VERSION})")
    parser.add_argument("--final", action="store_true", help="zusätzlich das Final prüfen (~4 min)")
    parser.add_argument("--nur-final", action="store_true", help="nur das Final prüfen")
    parser.add_argument("--freigeben", action="store_true", help="bei Erfolg freigeben und engine/aktuell umschalten")
    parser.add_argument("--trotzdem", action="store_true", help="auch bei Abweichung freigeben")
    parser.add_argument("--referenz-anlegen", action="store_true", help="Referenzbilder mit dieser Version neu anlegen")
    parser.add_argument("--home", default=os.environ.get("STUDIO_HOME", "~/Projekte/studio"))
    parser.add_argument("--studio-port", type=int, default=int(os.environ.get("STUDIO_PORT", "8790")))
    args = parser.parse_args(argv)
    presets = ["final"] if args.nur_final else (["entwurf", "final"] if args.final else ["entwurf"])
    try:
        report = run_check(
            home=Path(args.home), version=args.version, presets=presets, release=args.freigeben,
            force=args.trotzdem, make_reference=args.referenz_anlegen, studio_port=args.studio_port,
        )
    except CheckError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return exc.code
    print("Ergebnis: " + ("in Ordnung" if report["ok"] else "abweichend"))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
