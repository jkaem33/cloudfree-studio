"""Betrieb: Mac wach halten, Akku, Arbeitsspeicher, Speicherplatz und „Später rechnen“.

Alles hier liest nur, was macOS ohne Rechte hergibt (`pmset -g batt`, `vm_stat`,
`sysctl`, `shutil.disk_usage`) und startet höchstens `caffeinate`. Die Regeln für
die Bild-Warteschlange (Akku-Pause, Platz, Speicherwächter, Später rechnen) stehen
in `Betrieb`; der JobManager fragt sie vor jedem Start ab.

- Wach halten: pro Engine-Lauf `caffeinate -i -w <pid>` (endet mit dem Prozess),
  pro Chat-Antwort `caffeinate -i -w <server-pid>`, das nach der Antwort beendet
  wird. Bei zugeklapptem Air auf Akku hilft das nicht (macOS schläft trotzdem).
- Akku: unter 20 % auf Akku startet kein neuer Auftrag; weiter geht es am Netzteil
  oder ab 25 % (Abstand, damit es nicht hin und her springt).
- Speicherwächter: frei = freie + inaktive + spekulative + löschbare Seiten (wie im
  Labor). Vor dem Engine-Start wartet der Auftrag, bis genug frei ist, höchstens
  `memory_wait_max` Sekunden; dann startet er trotzdem.
- Später rechnen: Ein Final mit `spaeter` läuft erst, wenn nichts anderes wartet,
  der Mac am Netzteil hängt (bei „nacht“ zusätzlich zwischen 22 und 7 Uhr) und seit
  dem letzten Engine-Lauf die Abkühlpause vorbei ist.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

log = logging.getLogger("studio.betrieb")

GB = 1024**3

CAFFEINATE = Path("/usr/bin/caffeinate")
PMSET = Path("/usr/bin/pmset")
VM_STAT = Path("/usr/bin/vm_stat")
SYSCTL = Path("/usr/sbin/sysctl")

# Akku-Regel
BATTERY_PAUSE_BELOW = 20
BATTERY_RESUME_AT = 25

# Speicherplatz: so viel muss vor einem Render frei sein
DISK_MIN_FREE_BYTES = 2 * GB

# Speicherwächter: so viel muss vor dem Engine-Start frei sein (Labor: RSS bis 8,8 GB)
MEMORY_NEEDED_BYTES = {"entwurf": 10 * GB, "final": 11 * GB}
MEMORY_WAIT_MAX_SECONDS = 10 * 60
MEMORY_POLL_SECONDS = 5.0

# Später rechnen
LATER_MODES = ("netzteil", "nacht")
NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 7
COOLDOWN_SECONDS = 180.0

POLL_SECONDS = 30.0

PRESSURE_NAMES = {1: "normal", 2: "erhoeht", 4: "kritisch"}

_BATT_SOURCE_RE = re.compile(r"Now drawing from '([^']+)'")
_BATT_LINE_RE = re.compile(r"(\d{1,3})%;\s*([^;]+);")
_VM_PAGE_RE = re.compile(r"page size of (\d+) bytes")
_VM_LINE_RE = re.compile(r'^"?([A-Za-z][A-Za-z \-]+?)"?:\s+(\d+)\.?\s*$')
_SWAP_RE = re.compile(r"(total|used|free)\s*=\s*([\d.,]+)([KMG])")


def _gb(n: float | int | None) -> str:
    """Bytes als „7,9 GB“ (eine Nachkommastelle, deutsches Komma)."""
    if n is None:
        return "?"
    return f"{n / GB:.1f}".replace(".", ",") + " GB"


ENGINE_CHECK_LOCK = ".pruefung.lock"


def read_engine_check_lock(path: Path) -> int | None:
    """PID aus engine/.pruefung.lock, wenn der Prozess noch lebt; sonst None (auch bei Resten)."""
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        pid = int(text.split()[0])
    except (ValueError, IndexError):
        return None
    if pid <= 0:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return pid  # lebt, gehört nur einem anderen Benutzer
    except OSError:
        return None
    return pid


def _run(argv: list[str], timeout: float = 3.0) -> str | None:
    """Kleines Systemprogramm ausführen; None, wenn es fehlt oder scheitert."""
    try:
        out = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C"},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout


# ---- Akku -------------------------------------------------------------------
def parse_pmset(text: str | None) -> dict[str, Any]:
    """`pmset -g batt` lesen: Stromquelle, Ladestand, lädt."""
    info: dict[str, Any] = {"source": None, "percent": None, "charging": None, "has_battery": False}
    if not text:
        return info
    m = _BATT_SOURCE_RE.search(text)
    if m:
        src = m.group(1).lower()
        info["source"] = "akku" if "battery" in src else ("netzteil" if "ac" in src else None)
    for line in text.splitlines():
        if "InternalBattery" not in line:
            continue
        info["has_battery"] = True
        b = _BATT_LINE_RE.search(line)
        if b:
            info["percent"] = max(0, min(100, int(b.group(1))))
            state = b.group(2).strip().lower()
            info["charging"] = state in ("charging", "finishing charge")
        break
    return info


def read_power() -> dict[str, Any]:
    return parse_pmset(_run([str(PMSET), "-g", "batt"]))


# ---- Arbeitsspeicher --------------------------------------------------------
def parse_vm_stat(text: str | None) -> dict[str, int]:
    pages: dict[str, int] = {}
    if not text:
        return pages
    m = _VM_PAGE_RE.search(text)
    pages["page_size"] = int(m.group(1)) if m else 16384
    for line in text.splitlines():
        lm = _VM_LINE_RE.match(line.strip())
        if lm:
            pages[lm.group(1).strip().lower()] = int(lm.group(2))
    return pages


def parse_swap(text: str | None) -> dict[str, int] | None:
    if not text:
        return None
    units = {"K": 1024, "M": 1024**2, "G": 1024**3}
    out: dict[str, int] = {}
    for key, num, unit in _SWAP_RE.findall(text):
        out[key] = int(float(num.replace(",", ".")) * units[unit])
    return out or None


def available_bytes(pages: dict[str, int]) -> int | None:
    """Frei = freie + inaktive + spekulative + löschbare Seiten (Definition aus dem Labor)."""
    if not pages or "pages free" not in pages:
        return None
    size = pages.get("page_size", 16384)
    total = sum(pages.get(k, 0) for k in ("pages free", "pages inactive", "pages speculative", "pages purgeable"))
    return total * size


def read_memory() -> dict[str, Any]:
    pages = parse_vm_stat(_run([str(VM_STAT)]))
    level_raw = _run([str(SYSCTL), "-n", "kern.memorystatus_vm_pressure_level"])
    try:
        level = int((level_raw or "").strip())
    except ValueError:
        level = None
    swap = parse_swap(_run([str(SYSCTL), "-n", "vm.swapusage"]))
    total_raw = _run([str(SYSCTL), "-n", "hw.memsize"])
    try:
        total = int((total_raw or "").strip())
    except ValueError:
        total = None
    return {
        "available": available_bytes(pages),
        "total": total,
        "pressure": PRESSURE_NAMES.get(level or 0) if level else None,
        "swap_used": swap.get("used") if swap else None,
    }


# ---- Speicherplatz -----------------------------------------------------------
def read_disk(path: Path) -> dict[str, Any]:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        usage = shutil.disk_usage(p)
    except OSError:
        return {"free": None, "total": None}
    return {"free": usage.free, "total": usage.total}


def folder_size(path: Path) -> int:
    """Belegter Platz eines Ordners (Dateien, ohne Symlinks zu folgen)."""
    total = 0
    try:
        for root, _dirs, files in os.walk(path, followlinks=False):
            for name in files:
                try:
                    st = os.lstat(os.path.join(root, name))
                except OSError:
                    continue
                total += getattr(st, "st_blocks", 0) * 512 or st.st_size
    except OSError:
        return total
    return total


# ---- Wach halten ---------------------------------------------------------------
class KeepAwake:
    """`caffeinate -i` für Engine-Läufe und Chat-Antworten (ohne sudo)."""

    def __init__(self, binary: Path | None = CAFFEINATE, enabled: bool = True) -> None:
        self.binary = Path(binary) if binary else None
        self.enabled = enabled and self.binary is not None and self.binary.is_file()
        self._procs: list[tuple[subprocess.Popen, str]] = []

    def _spawn(self, pid: int, reason: str) -> subprocess.Popen | None:
        if not self.enabled:
            return None
        try:
            proc = subprocess.Popen(
                [str(self.binary), "-i", "-w", str(int(pid))],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        except OSError:
            log.warning("caffeinate ließ sich nicht starten")
            return None
        self._procs.append((proc, reason))
        return proc

    def for_pid(self, pid: int, reason: str = "bild") -> subprocess.Popen | None:
        """Wach halten, solange der Prozess `pid` läuft (endet von selbst)."""
        return self._spawn(pid, reason)

    def release(self, proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass
        self._procs = [(p, r) for p, r in self._procs if p is not proc]

    @contextmanager
    def hold(self, reason: str = "chat") -> Iterator[None]:
        """Wach halten bis zum Ende des Blocks; endet auch, wenn der Server stirbt."""
        proc = self._spawn(os.getpid(), reason)
        try:
            yield
        finally:
            self.release(proc)

    def active(self) -> list[str]:
        self._procs = [(p, r) for p, r in self._procs if p.poll() is None]
        return [r for _p, r in self._procs]

    def view(self) -> dict[str, Any]:
        return {"available": self.enabled, "active": self.active()}

    def stop_all(self) -> None:
        for proc, _r in list(self._procs):
            self.release(proc)


# ---- Regeln für die Warteschlange ---------------------------------------------------
class Betrieb:
    """Zustand von Akku, Speicher und Platz plus die Regeln vor einem Render."""

    def __init__(
        self,
        *,
        home: Path,
        power_reader: Callable[[], dict[str, Any]] | None = read_power,
        memory_reader: Callable[[], dict[str, Any]] | None = read_memory,
        disk_reader: Callable[[Path], dict[str, Any]] | None = read_disk,
        keep_awake: KeepAwake | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        poll_seconds: float = POLL_SECONDS,
        disk_min_free: int = DISK_MIN_FREE_BYTES,
        memory_needed: dict[str, int] | None = None,
        memory_wait_max: float = MEMORY_WAIT_MAX_SECONDS,
        memory_poll: float = MEMORY_POLL_SECONDS,
        cooldown_seconds: float = COOLDOWN_SECONDS,
        engine_check_lock: Path | None = None,
    ) -> None:
        self.home = Path(home)
        # engine/.pruefung.lock von scripts/engine-pruefen.sh: solange es lebt, startet kein Auftrag
        self.engine_check_lock = engine_check_lock
        self.power_reader = power_reader
        self.memory_reader = memory_reader
        self.disk_reader = disk_reader
        self.keep_awake = keep_awake or KeepAwake(enabled=False)
        self.clock = clock
        self.now = now
        self.poll_seconds = poll_seconds
        self.disk_min_free = disk_min_free
        self.memory_needed = dict(MEMORY_NEEDED_BYTES if memory_needed is None else memory_needed)
        self.memory_wait_max = memory_wait_max
        self.memory_poll = memory_poll
        self.cooldown_seconds = cooldown_seconds
        # „Später rechnen · nachts“ ab dieser Stunde (Einstellungen), bis NIGHT_END_HOUR
        self.night_start_hour = NIGHT_START_HOUR

        self.power: dict[str, Any] = parse_pmset(None)
        self.memory: dict[str, Any] = {"available": None, "total": None, "pressure": None, "swap_used": None}
        self.disk: dict[str, Any] = {"free": None, "total": None}
        self.paused = False  # Akku-Pause (mit Abstand zwischen 20 und 25 %)
        self.last_engine_end: float | None = None
        self.on_change: Callable[[], None] | None = None
        self.on_resume: Callable[[], None] | None = None

    # ---- Messen -------------------------------------------------------------
    def refresh(self) -> bool:
        """Akku, Speicher und Platz neu lesen. True, wenn sich die Regeln geändert haben."""
        before = (self.power.get("source"), self.power.get("percent"), self.paused, self._disk_low(),
                  self.engine_check_pid() is not None)
        if self.power_reader:
            try:
                self.power = self.power_reader()
            except Exception:  # noqa: BLE001
                log.exception("Akku-Zustand nicht lesbar")
        if self.memory_reader:
            try:
                self.memory = self.memory_reader()
            except Exception:  # noqa: BLE001
                log.exception("Speicher-Zustand nicht lesbar")
        if self.disk_reader:
            try:
                self.disk = self.disk_reader(self.home)
            except Exception:  # noqa: BLE001
                log.exception("Speicherplatz nicht lesbar")
        self._update_pause()
        after = (self.power.get("source"), self.power.get("percent"), self.paused, self._disk_low(),
                 self.engine_check_pid() is not None)
        return before != after

    async def run(self) -> None:
        while True:
            try:
                changed = await asyncio.to_thread(self.refresh)
            except Exception:  # noqa: BLE001
                log.exception("Betriebszustand nicht lesbar")
                changed = False
            if changed:
                if self.on_change:
                    self.on_change()
                if self.on_resume:
                    self.on_resume()  # Worker wecken: Pause vorbei oder Netzteil dran
            await asyncio.sleep(self.poll_seconds)

    # ---- Akku -----------------------------------------------------------------
    @property
    def on_battery(self) -> bool:
        return self.power.get("source") == "akku"

    def _update_pause(self) -> None:
        pct = self.power.get("percent")
        if not self.on_battery or pct is None:
            self.paused = False
        elif pct < BATTERY_PAUSE_BELOW:
            self.paused = True
        elif pct >= BATTERY_RESUME_AT:
            self.paused = False

    def _disk_low(self) -> bool:
        free = self.disk.get("free")
        return free is not None and free < self.disk_min_free

    def queue_gate(self) -> tuple[str, str] | None:
        """Grund, warum gerade gar kein Auftrag startet: (Art, Text) oder None."""
        if self.paused:
            pct = self.power.get("percent")
            return (
                "akku",
                f"Pausiert: Akku bei {pct} %. Am Netzteil oder ab {BATTERY_RESUME_AT} % geht es weiter.",
            )
        engine_gate = self.engine_check_gate()
        if engine_gate is not None:
            return engine_gate
        return self._disk_gate()

    def engine_check_pid(self) -> int | None:
        """PID von scripts/engine-pruefen.sh, falls es gerade rechnet (Sperrdatei mit lebender PID)."""
        if self.engine_check_lock is None:
            return None
        return read_engine_check_lock(self.engine_check_lock)

    def engine_check_gate(self) -> tuple[str, str] | None:
        if self.engine_check_pid() is None:
            return None
        return (
            "engine",
            "Pausiert: Die Bild-Engine wird gerade geprüft (engine-pruefen.sh). Danach geht es weiter.",
        )

    def _disk_gate(self) -> tuple[str, str] | None:
        if not self._disk_low():
            return None
        return (
            "platz",
            f"Zu wenig Speicherplatz: {_gb(self.disk.get('free'))} frei, mindestens "
            f"{_gb(self.disk_min_free)} nötig. Räum Platz frei, dann geht es weiter.",
        )

    def disk_check_now(self) -> tuple[str, str] | None:
        """Platz direkt vor dem Render frisch prüfen (der letzte Messwert ist bis zu 30 s alt)."""
        if self.disk_reader:
            try:
                self.disk = self.disk_reader(self.home)
            except Exception:  # noqa: BLE001
                return None
        return self._disk_gate()

    # ---- Später rechnen -----------------------------------------------------------
    def is_night(self) -> bool:
        h = self.now().hour
        start = self.night_start_hour
        if start < NIGHT_END_HOUR:  # z. B. ab 0 Uhr: nur 0–7 Uhr
            return start <= h < NIGHT_END_HOUR
        return h >= start or h < NIGHT_END_HOUR

    def _local_time(self, seconds_from_now: float) -> str:
        return (self.now() + timedelta(seconds=max(0.0, seconds_from_now))).strftime("%H:%M")

    def later_gate(self, mode: str, others_waiting: bool) -> tuple[str, str] | None:
        """Warum ein „später“-Auftrag noch nicht startet, sonst None."""
        if others_waiting:
            return ("spaeter", "Später rechnen: startet, wenn die anderen Aufträge fertig sind.")
        if self.power.get("has_battery") and self.power.get("source") != "netzteil":
            when = " und nachts" if mode == "nacht" else ""
            return ("spaeter", f"Später rechnen: startet am Netzteil{when}.")
        if mode == "nacht" and not self.is_night():
            return ("spaeter", f"Später rechnen: startet heute Nacht ab {self.night_start_hour} Uhr.")
        if self.last_engine_end is not None:
            left = self.cooldown_seconds - (self.clock() - self.last_engine_end)
            if left > 0:
                return ("abkuehlen", f"Abkühlpause bis {self._local_time(left)}, dann startet das Final.")
        return None

    def engine_finished(self) -> None:
        self.last_engine_end = self.clock()

    # ---- Speicherwächter ------------------------------------------------------------
    def memory_gate(self, preset: str) -> tuple[str, str] | None:
        """Frisch messen: Ist genug Arbeitsspeicher frei für die Bild-Engine?"""
        if self.memory_reader:
            try:
                self.memory = self.memory_reader()
            except Exception:  # noqa: BLE001
                return None
        need = self.memory_needed.get(preset, max(self.memory_needed.values(), default=0))
        free = self.memory.get("available")
        if self.memory.get("pressure") == "kritisch":
            return ("speicher", "Wartet auf Arbeitsspeicher: Der Speicherdruck ist kritisch. Schließ andere Apps.")
        if free is not None and need and free < need:
            return (
                "speicher",
                f"Wartet auf Arbeitsspeicher: {_gb(free)} frei, {_gb(need)} nötig. Andere Apps belegen gerade viel.",
            )
        return None

    # ---- Ansicht ---------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        gate = self.queue_gate()
        return {
            "power": {
                "source": self.power.get("source"),
                "percent": self.power.get("percent"),
                "charging": self.power.get("charging"),
                "has_battery": bool(self.power.get("has_battery")),
            },
            "paused": gate[1] if gate else None,
            "pause_kind": gate[0] if gate else None,
            "memory": {
                "available": self.memory.get("available"),
                "total": self.memory.get("total"),
                "pressure": self.memory.get("pressure"),
                "swap_used": self.memory.get("swap_used"),
            },
            "disk": {
                "free": self.disk.get("free"),
                "total": self.disk.get("total"),
                "min_free": self.disk_min_free,
            },
            "awake": self.keep_awake.view(),
            "night": self.is_night(),
        }
