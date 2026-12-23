"""Operations: keep the Mac awake, battery, memory, disk space and "Render later".

Everything here only reads what macOS gives without privileges (`pmset -g batt`,
`vm_stat`, `sysctl`, `shutil.disk_usage`) and at most starts `caffeinate`. The rules
for the image queue (battery pause, space, memory guard, render later) live in
`Betrieb`; the JobManager asks them before every start.

- Keep awake: per engine run `caffeinate -i -w <pid>` (ends with the process), per
  chat answer `caffeinate -i -w <server-pid>`, which is stopped after the answer.
  With a closed Air on battery this does not help (macOS sleeps anyway).
- Battery: below 20 % on battery no new job starts; it continues on power or from
  25 % (a gap, so it does not flip back and forth).
- Memory guard: free = free + inactive + speculative + purgeable pages (as in the
  lab). Before the engine starts, the job waits until enough is free, at most
  `memory_wait_max` seconds; then it starts anyway.
- Render later: a final with `spaeter` runs only when nothing else waits, the Mac is
  on power (with "nacht" also between 22:00 and 7:00) and the cool-down pause since
  the last engine run is over.

Windows and Linux (2.0): power, memory and keep-awake come from `platform_support`
(`/sys/class/power_supply`, `/proc/meminfo` + PSI, `systemd-inhibit`;
GetSystemPowerStatus, GlobalMemoryStatusEx, SetThreadExecutionState). The macOS
code below is unchanged; the dicts have the same keys and German values.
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

from . import i18n, platform_support
from .i18n import msg

i18n.register({
    # Reasons why the image queue waits (status "paused", job "hold")
    "betrieb.battery_pause": {
        "en": "Paused: battery at {percent} %. It continues on power or from {resume} %.",
        "de": "Pausiert: Akku bei {percent} %. Am Netzteil oder ab {resume} % geht es weiter.",
    },
    "betrieb.engine_check": {
        "en": "Paused: the image engine is being checked right now (verify-engine.sh). It continues afterwards.",
        "de": "Pausiert: Die Bild-Engine wird gerade geprüft (verify-engine.sh). Danach geht es weiter.",
    },
    "betrieb.disk_low": {
        "en": "Not enough storage: {free} free, at least {needed} needed. Free up some space, then it continues.",
        "de": "Zu wenig Speicherplatz: {free} frei, mindestens {needed} nötig. Räum Platz frei, dann geht es weiter.",
    },
    "betrieb.later_after_others": {
        "en": "Render later: starts when the other jobs are finished.",
        "de": "Später rechnen: startet, wenn die anderen Aufträge fertig sind.",
    },
    "betrieb.later_power": {"en": "Render later: starts on power.", "de": "Später rechnen: startet am Netzteil."},
    "betrieb.later_power_night": {
        "en": "Render later: starts on power and at night.",
        "de": "Später rechnen: startet am Netzteil und nachts.",
    },
    "betrieb.later_night": {
        "en": "Render later: starts tonight from {hour}:00.",
        "de": "Später rechnen: startet heute Nacht ab {hour} Uhr.",
    },
    "betrieb.cooldown": {
        "en": "Cool-down pause until {time}, then the image starts.",
        "de": "Abkühlpause bis {time}, dann startet das Bild.",
    },
    "betrieb.memory_critical": {
        "en": "Waiting for memory: memory pressure is critical. Close other apps.",
        "de": "Wartet auf Arbeitsspeicher: Der Speicherdruck ist kritisch. Schließ andere Apps.",
    },
    "betrieb.no_memory_critical": {
        "en": "Not enough memory right now: memory pressure is critical. Close other apps and try again.",
        "de": "Gerade ist zu wenig Arbeitsspeicher frei: Der Speicherdruck ist kritisch. Schließ andere Apps und versuch es noch einmal.",
    },
    "betrieb.no_memory_low": {
        "en": "Not enough free memory: {free} free, {needed} needed. Close other apps and try again.",
        "de": "Zu wenig freier Arbeitsspeicher: {free} frei, {needed} nötig. Schließ andere Apps und versuch es noch einmal.",
    },
    "betrieb.memory_low": {
        "en": "Waiting for memory: {free} free, {needed} needed. Other apps are using a lot right now.",
        "de": "Wartet auf Arbeitsspeicher: {free} frei, {needed} nötig. Andere Apps belegen gerade viel.",
    },
})

log = logging.getLogger("studio.operations")

GB = 1024**3
DISK_GB = 1000**3  # as the Finder and the interface count disk space

CAFFEINATE = Path("/usr/bin/caffeinate")
PMSET = Path("/usr/bin/pmset")
VM_STAT = Path("/usr/bin/vm_stat")
SYSCTL = Path("/usr/sbin/sysctl")

# Battery rule
BATTERY_PAUSE_BELOW = 20
BATTERY_RESUME_AT = 25

# Disk space: this much must be free before a render
DISK_MIN_FREE_BYTES = 2 * DISK_GB

# Memory guard: this much must be free before the engine starts (lab: RSS up to 8.8 GB)
MEMORY_NEEDED_BYTES = {"entwurf": 10 * GB}
MEMORY_WAIT_MAX_SECONDS = 10 * 60
MEMORY_POLL_SECONDS = 5.0

# Render later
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


def _gb(n: float | int | None, unit: int = GB) -> str:
    """Bytes as "7.9 GB" / "7,9 GB" (one decimal, separator of the current language). Memory is binary, disks are not."""
    if n is None:
        return "?"
    return i18n.fmt_decimal(n / unit, 1) + " GB"


ENGINE_CHECK_LOCK = ".pruefung.lock"


def read_engine_check_lock(path: Path) -> int | None:
    """PID from engine/.pruefung.lock if the process still lives; else None (also for leftovers)."""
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
    if platform_support.IS_WINDOWS:
        # os.kill(pid, 0) would send CTRL_C_EVENT on Windows
        return pid if platform_support.pid_alive(pid) else None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return pid  # alive, just belongs to another user
    except OSError:
        return None
    return pid


def _run(argv: list[str], timeout: float = 3.0) -> str | None:
    """Run a small system program; None if it is missing or fails."""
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


# ---- Battery -------------------------------------------------------------------
def parse_pmset(text: str | None) -> dict[str, Any]:
    """Read `pmset -g batt`: power source, charge level, charging."""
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
    if not platform_support.IS_MACOS:
        return platform_support.read_power()
    return parse_pmset(_run([str(PMSET), "-g", "batt"]))


# ---- Memory ------------------------------------------------------------------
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
    """Free = free + inactive + speculative + purgeable pages (definition from the lab)."""
    if not pages or "pages free" not in pages:
        return None
    size = pages.get("page_size", 16384)
    total = sum(pages.get(k, 0) for k in ("pages free", "pages inactive", "pages speculative", "pages purgeable"))
    return total * size


def read_memory() -> dict[str, Any]:
    if not platform_support.IS_MACOS:
        return platform_support.read_memory()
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


# ---- Disk space --------------------------------------------------------------
def read_disk(path: Path) -> dict[str, Any]:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        usage = shutil.disk_usage(p)
    except OSError:
        return {"free": None, "total": None}
    return {"free": platform_support.disk_free(p), "total": usage.total}


def folder_size(path: Path) -> int:
    """Space used by a folder (files, without following symlinks)."""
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


# ---- Keep awake ----------------------------------------------------------------
class KeepAwake:
    """`caffeinate -i` for engine runs and chat answers (without sudo).

    Windows and Linux: the handles of `platform_support.keep_awake_for_pid`
    (SetThreadExecutionState, systemd-inhibit). An explicitly given program other than
    /usr/bin/caffeinate is started the caffeinate way on every system (tests).
    """

    def __init__(self, binary: Path | None = CAFFEINATE, enabled: bool = True) -> None:
        self.binary = Path(binary) if binary else None
        custom = self.binary is not None and self.binary != CAFFEINATE
        # "caffeinate" | "windows" | "systemd-inhibit" | None
        self.method = (
            "caffeinate" if platform_support.IS_MACOS or custom else platform_support.keep_awake_method()
        )
        if self.method == "caffeinate":
            self.enabled = enabled and self.binary is not None and self.binary.is_file()
        else:
            self.enabled = enabled and self.method is not None
        self._procs: list[tuple[Any, str]] = []

    def _spawn(self, pid: int, reason: str) -> Any:
        if not self.enabled:
            return None
        if self.method != "caffeinate":
            handle = platform_support.keep_awake_for_pid(pid, reason)
            if handle is None:
                log.warning("Could not keep the computer awake (%s)", self.method)
                return None
            self._procs.append((handle, reason))
            return handle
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
            log.warning("Could not start caffeinate")
            return None
        self._procs.append((proc, reason))
        return proc

    def for_pid(self, pid: int, reason: str = "bild") -> Any:
        """Keep awake while the process `pid` runs (ends by itself)."""
        return self._spawn(pid, reason)

    def release(self, proc: Any) -> None:
        """End a keep-awake: a caffeinate Popen or a platform_support handle."""
        if proc is None:
            return
        if not isinstance(proc, subprocess.Popen):
            try:
                proc.release()
            except Exception:  # noqa: BLE001
                log.debug("Keep-awake handle could not be released", exc_info=True)
            self._procs = [(p, r) for p, r in self._procs if p is not proc]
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
        """Keep awake until the end of the block; also ends if the server dies."""
        proc = self._spawn(os.getpid(), reason)
        try:
            yield
        finally:
            self.release(proc)

    def active(self) -> list[str]:
        self._procs = [(p, r) for p, r in self._procs if p.poll() is None]
        return [r for _p, r in self._procs]

    def view(self) -> dict[str, Any]:
        return {"available": self.enabled, "active": self.active(), "method": self.method}

    def stop_all(self) -> None:
        for proc, _r in list(self._procs):
            self.release(proc)


# ---- Rules for the queue -----------------------------------------------------------
class Betrieb:
    """State of battery, memory and space plus the rules before a render."""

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
        # engine/.pruefung.lock from scripts/verify-engine.sh: while it lives, no job starts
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
        # "Render later · at night" from this hour (settings) until NIGHT_END_HOUR
        self.night_start_hour = NIGHT_START_HOUR

        self.power: dict[str, Any] = parse_pmset(None)
        self.memory: dict[str, Any] = {"available": None, "total": None, "pressure": None, "swap_used": None}
        self.disk: dict[str, Any] = {"free": None, "total": None}
        self.paused = False  # Battery pause (with a gap between 20 and 25 %)
        self.last_engine_end: float | None = None
        self.on_change: Callable[[], None] | None = None
        self.on_resume: Callable[[], None] | None = None

    # ---- Measure ------------------------------------------------------------
    def refresh(self) -> bool:
        """Read battery, memory and space again. True if the rules changed."""
        before = self._rules()
        if self.power_reader:
            try:
                self.power = self.power_reader()
            except Exception:  # noqa: BLE001
                log.exception("Battery state not readable")
        if self.memory_reader:
            try:
                self.memory = self.memory_reader()
            except Exception:  # noqa: BLE001
                log.exception("Memory state not readable")
        if self.disk_reader:
            try:
                self.disk = self.disk_reader(self.home)
            except Exception:  # noqa: BLE001
                log.exception("Disk space not readable")
        self._update_pause()
        return before != self._rules()

    def _rules(self) -> tuple[Any, ...]:
        return (self.power.get("source"), self.power.get("percent"), self.paused, self._disk_low(),
                self.engine_check_pid() is not None, self.memory.get("pressure"))

    async def run(self) -> None:
        # what was told last, not what this read changed: a schedule that is due reads the state as well
        told = self._rules()
        while True:
            try:
                await asyncio.to_thread(self.refresh)
            except Exception:  # noqa: BLE001
                log.exception("Operating state not readable")
            if (now := self._rules()) != told:
                told = now
                if self.on_change:
                    self.on_change()
                if self.on_resume:
                    self.on_resume()  # Wake the worker: pause over or on power
            await asyncio.sleep(self.poll_seconds)

    # ---- Battery --------------------------------------------------------------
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
        """Reason why no job starts at all right now: (kind, text) or None."""
        if self.paused:
            pct = self.power.get("percent")
            return ("akku", msg("betrieb.battery_pause", percent=str(pct), resume=str(BATTERY_RESUME_AT)))
        engine_gate = self.engine_check_gate()
        if engine_gate is not None:
            return engine_gate
        return self._disk_gate()

    def engine_check_pid(self) -> int | None:
        """PID of scripts/verify-engine.sh if it is rendering right now (lock file with a living PID)."""
        if self.engine_check_lock is None:
            return None
        return read_engine_check_lock(self.engine_check_lock)

    def engine_check_gate(self) -> tuple[str, str] | None:
        if self.engine_check_pid() is None:
            return None
        return ("engine", msg("betrieb.engine_check"))

    def _disk_gate(self) -> tuple[str, str] | None:
        if not self._disk_low():
            return None
        return ("platz", msg("betrieb.disk_low", free=_gb(self.disk.get("free"), DISK_GB), needed=_gb(self.disk_min_free, DISK_GB)))

    def disk_check_now(self) -> tuple[str, str] | None:
        """Check the space right before the render (the last value may be up to 30 s old)."""
        if self.disk_reader:
            try:
                self.disk = self.disk_reader(self.home)
            except Exception:  # noqa: BLE001
                return None
        return self._disk_gate()

    # ---- Render later --------------------------------------------------------------
    def is_night(self) -> bool:
        h = self.now().hour
        start = self.night_start_hour
        if start < NIGHT_END_HOUR:  # e.g. from 0:00: only 0–7
            return start <= h < NIGHT_END_HOUR
        return h >= start or h < NIGHT_END_HOUR

    def _local_time(self, seconds_from_now: float) -> str:
        return (self.now() + timedelta(seconds=max(0.0, seconds_from_now))).strftime("%H:%M")

    def later_gate(self, mode: str, others_waiting: bool) -> tuple[str, str] | None:
        """Why a "later" job does not start yet, else None."""
        if others_waiting:
            return ("spaeter", msg("betrieb.later_after_others"))
        if self.power.get("has_battery") and self.power.get("source") != "netzteil":
            return ("spaeter", msg("betrieb.later_power_night" if mode == "nacht" else "betrieb.later_power"))
        if mode == "nacht" and not self.is_night():
            return ("spaeter", msg("betrieb.later_night", hour=str(self.night_start_hour)))
        if self.last_engine_end is not None:
            left = self.cooldown_seconds - (self.clock() - self.last_engine_end)
            if left > 0:
                return ("abkuehlen", msg("betrieb.cooldown", time=self._local_time(left)))
        return None

    def engine_finished(self) -> None:
        self.last_engine_end = self.clock()

    # ---- Memory guard ---------------------------------------------------------------
    def memory_gate(self, preset: str, needed: int | None = None, waits: bool = True) -> tuple[str, str] | None:
        """Measure afresh: is enough memory free for the image engine?

        `needed` (bytes) overrides the value of the preset (an engine that knows its
        model's size, e.g. stable-diffusion.cpp). `waits`: False for a request that is refused
        now and does not start by itself later; the text then does not promise that.
        """
        if self.memory_reader:
            try:
                self.memory = self.memory_reader()
            except Exception:  # noqa: BLE001
                return None
        if needed is not None:
            need = needed
        else:
            need = self.memory_needed.get(preset, max(self.memory_needed.values(), default=0))
        free = self.memory.get("available")
        if self.memory.get("pressure") == "kritisch":
            return ("speicher", msg("betrieb.memory_critical" if waits else "betrieb.no_memory_critical"))
        if free is not None and need and free < need:
            return ("speicher", msg("betrieb.memory_low" if waits else "betrieb.no_memory_low", free=_gb(free), needed=_gb(need)))
        return None

    # ---- View -----------------------------------------------------------------------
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
