"""Measured duration per (engine, preset, megapixels) for estimates and display.

Keys in the timing file (`timing.json` in the data folder): "<engine>:<preset>@<megapixels>",
e.g. "drawthings:entwurf@1.09" or "sdcpp:entwurf@1.09". Older keys without an engine
("entwurf@1.09") also count for the Draw Things Engine. Keys of unknown engines (not in
`START_SECONDS`) are ignored when reading and dropped at the next write; every engine
Studio knows is therefore listed there at import time.

An engine with several models measures each of them: "sdcpp:entwurf-<model id>@1.09". Keys that name no
model are from 4.0.1 and older; they count for the model chosen when the file is read.

An entry holds ONLY real runs (Studio wall clock from process start to the end):

    {"seconds": <moving average of the runs>, "count": <number of runs>,
     "runs": [<last runs in s>], "last": <last run>}

The moving average starts with the first measurement, not with the guide value.
Without a measurement the guide value from the engine's measurement table applies
(`measured_seconds`), and `estimate()` says so explicitly ("Richtwert", guide value).

Older entries (without "runs") had started the average with the guide value (first
run 30 %, guide value 70 %). Of that only "last" is a pure measurement, so they
are reset to that one run.
"""

from __future__ import annotations

from pathlib import Path

from .engine import DRAWTHINGS_ID, PRESETS, REFERENCE_PIXELS, RUN_KIND_SECONDS
from .storage import read_json, write_json

ALPHA = 0.3  # Weight of the newest measurement in the exponential average

# Guide values at 1216x896 from the engine's measurement table (only without an own measurement)
# Plus the runs with an input image (editing, upscaling)
START_SECONDS: dict[str, dict[str, float]] = {
    DRAWTHINGS_ID: {**{key: float(p["measured_seconds"]) for key, p in PRESETS.items()}, **RUN_KIND_SECONDS},
    # stable-diffusion.cpp (Windows, Linux): rough values for a mid-range GPU and the default
    # model (Z-Image Turbo), not measured. SdCppEngine replaces them with the guide values of
    # the installed model and build (register_guides) when it is created.
    "sdcpp": {
        "entwurf": 20.0,
        "entwurf-bild": 25.0,
        "hochskalieren-x2": 10.0,
        "hochskalieren-x4": 15.0,
    },
}


# The chosen model of an engine that has several
MODELS: dict[str, str] = {}


def register_guides(engine_id: str, table: dict[str, float], model: str | None = None) -> None:
    """Set the guide values of an engine (before `Timing` reads the file, so its keys stay).

    Only positive numbers are taken; keys that are missing keep their current value.
    `model`: the chosen one, which these values are for.
    """
    if model:
        MODELS[engine_id] = model
    current = START_SECONDS.setdefault(engine_id, {})
    for key, value in table.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            current[key] = float(value)


def change_kind(model: str | None = None) -> str:
    """Key of a run with an input image; `model`: another model than the chosen one does it."""
    return f"entwurf-bild-{model}" if model else "entwurf-bild"


def megapixels(width: int, height: int) -> float:
    return round(width * height / 1_000_000, 2)


def _own_kind(preset: str, engine: str, model: str | None = None) -> str:
    """`preset` as the key names it. `model`: the one that made the picture (default: the chosen one)."""
    if engine in MODELS and preset in ("entwurf", "entwurf-bild"):
        return f"{preset}-{model or MODELS[engine]}"
    return preset


def timing_key(preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID, model: str | None = None) -> str:
    return f"{engine}:{_own_kind(preset, engine, model)}@{megapixels(width, height):.2f}"


def _split_key(key: str) -> tuple[str, str, float] | None:
    engine, sep, rest = key.rpartition(":")
    if not sep:
        engine = DRAWTHINGS_ID
    preset, _, mp = rest.partition("@")
    try:
        return engine, preset, float(mp)
    except ValueError:
        return None


MAX_RUNS = 20  # this many single runs per key stay stored
SOURCE_MEASURED = "gemessen"
SOURCE_GUIDE = "Richtwert"


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if v > 1 else None


def _clean_entry(entry: dict) -> dict | None:
    """Check an entry from the file; reset old entries to their last real measurement."""
    if isinstance(entry.get("runs"), list):
        runs = [v for v in (_seconds(x) for x in entry["runs"]) if v is not None][-MAX_RUNS:]
        if not runs:
            return None
        seconds = _seconds(entry.get("seconds")) or runs[-1]
        count = entry.get("count")
        count = count if isinstance(count, int) and count >= len(runs) else len(runs)
        return {"seconds": seconds, "count": count, "runs": runs, "last": runs[-1]}
    last = _seconds(entry.get("last"))
    if last is None:
        return None
    return {"seconds": last, "count": 1, "runs": [last], "last": last}


class Timing:
    def __init__(self, path: Path) -> None:
        self.path = path
        raw = read_json(path, {})
        data: dict[str, dict] = raw if isinstance(raw, dict) else {}
        # Old keys without an engine belong to the Draw Things Engine; keys of
        # unknown engines are dropped (and leave the file at the next write)
        self.data: dict[str, dict] = {}
        for key, entry in data.items():
            parts = _split_key(key)
            if not isinstance(entry, dict) or parts is None or parts[0] not in START_SECONDS:
                continue
            clean = _clean_entry(entry)
            if clean is None:
                continue
            engine, preset, mp = parts
            self.data.setdefault(f"{engine}:{_own_kind(preset, engine)}@{mp:.2f}", clean)

    def start_value(self, preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID) -> float:
        """Guide value from the engine's measurement table, scaled by the pixel count."""
        table = START_SECONDS.get(engine) or START_SECONDS[DRAWTHINGS_ID]
        base = table.get(preset) or float(PRESETS[preset]["measured_seconds"] if preset in PRESETS else 60.0)
        return base * (width * height) / REFERENCE_PIXELS

    def _scaled(self, preset: str, width: int, height: int, engine: str) -> float | None:
        """Other sizes of the same preset (same engine) were measured: seconds per megapixel."""
        rates = []
        preset = _own_kind(preset, engine)
        for key, e in self.data.items():
            parts = _split_key(key)
            if parts is None:
                continue
            eng, p, mpf = parts
            if eng == engine and p == preset and mpf > 0:
                rates.append(float(e["seconds"]) / mpf)
        if not rates:
            return None
        return sum(rates) / len(rates) * megapixels(width, height)

    def expected(self, preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID) -> float:
        """Expected duration for the progress display (measured, else the guide value)."""
        entry = self.data.get(timing_key(preset, width, height, engine))
        if entry:
            return float(entry["seconds"])
        scaled = self._scaled(preset, width, height, engine)
        if scaled is not None:
            return scaled
        return self.start_value(preset, width, height, engine)

    def estimate(self, preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID) -> dict:
        """For displaying the estimate: {seconds, count, source}.

        "gemessen" (measured) only if exactly this size already ran with this engine
        (count = number of runs). Otherwise "Richtwert" (guide value) with count 0:
        extrapolated from other sizes or from the engine's measurement table.
        """
        entry = self.data.get(timing_key(preset, width, height, engine))
        if entry:
            return {"seconds": round(float(entry["seconds"])), "count": int(entry["count"]),
                    "source": SOURCE_MEASURED}
        return {"seconds": round(self.expected(preset, width, height, engine)), "count": 0,
                "source": SOURCE_GUIDE}

    def record(self, preset: str, width: int, height: int, seconds: float, engine: str = DRAWTHINGS_ID,
               model: str | None = None) -> float:
        if seconds <= 1:
            return self.expected(preset, width, height, engine)
        key = timing_key(preset, width, height, engine, model)
        entry = self.data.get(key)
        if entry:
            value = ALPHA * seconds + (1 - ALPHA) * float(entry["seconds"])
            runs = [*entry["runs"], round(seconds, 2)][-MAX_RUNS:]
            count = int(entry["count"]) + 1
        else:
            value = seconds  # first measurement: no guide value in the average
            runs = [round(seconds, 2)]
            count = 1
        self.data[key] = {
            "seconds": round(value, 2),
            "count": count,
            "runs": runs,
            "last": round(seconds, 2),
        }
        write_json(self.path, self.data, mode=0o600)
        return value


# ---- Heat: sustained performance of the fanless Air -----------------------------
WAERME_ALPHA = 0.3  # weight of the newest run
WAERME_MIN_SAMPLING = 120.0  # throttling is fully there only after 2 min of sampling (lab l)
WAERME_MIN_STEPS = 12
WAERME_FACTOR_RANGE = (1.0, 3.0)


class Waerme:
    """Learned throttle factor F = (s/step at the end of long runs) / (s/step at the start).

    File `waerme.json` next to jobs.json: {"faktor", "laeufe", "dauer_s_pro_schritt",
    "start_s_pro_schritt"}. Without a long run the lab value (1.8) applies. Short runs
    (Turbo: 8 steps) hardly throttle and do not count.
    """

    def __init__(self, path: Path, default_factor: float) -> None:
        self.path = path
        self.default_factor = default_factor
        raw = read_json(path, {})
        data = raw if isinstance(raw, dict) else {}
        factor = _seconds_like(data.get("faktor"))
        lo, hi = WAERME_FACTOR_RANGE
        self.factor = min(hi, max(lo, factor)) if factor is not None else default_factor
        runs = data.get("laeufe")
        self.runs = runs if isinstance(runs, int) and runs >= 0 and factor is not None else 0
        self.sustained = _seconds_like(data.get("dauer_s_pro_schritt"))
        self.start = _seconds_like(data.get("start_s_pro_schritt"))

    def learn(self, *, first_rate: float | None, last_rate: float | None, sampling_seconds: float | None,
              steps: int) -> bool:
        """Add a finished run. True if it counted."""
        if first_rate is None or last_rate is None or sampling_seconds is None:
            return False
        if sampling_seconds < WAERME_MIN_SAMPLING or steps < WAERME_MIN_STEPS or first_rate <= 0:
            return False
        lo, hi = WAERME_FACTOR_RANGE
        observed = min(hi, max(lo, last_rate / first_rate))
        if self.runs == 0:
            self.factor = observed
        else:
            self.factor = WAERME_ALPHA * observed + (1 - WAERME_ALPHA) * self.factor
        self.runs += 1
        self.sustained = round(last_rate, 2)
        self.start = round(first_rate, 2)
        write_json(self.path, {
            "faktor": round(self.factor, 3),
            "laeufe": self.runs,
            "dauer_s_pro_schritt": self.sustained,
            "start_s_pro_schritt": self.start,
        }, mode=0o600)
        return True

    def view(self) -> dict:
        return {
            "faktor": round(self.factor, 2),
            "laeufe": self.runs,
            "quelle": SOURCE_MEASURED if self.runs else SOURCE_GUIDE,
            "dauer_s_pro_schritt": self.sustained,
            "start_s_pro_schritt": self.start,
        }


def _seconds_like(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if v > 0 else None
