"""Gemessene Dauer pro (Engine, Preset, Megapixel) für Schätzung und Anzeige.

Schlüssel in `daten/timing.json`: "<engine>:<preset>@<megapixel>", z. B.
"drawthings:entwurf@1.09". Ältere Schlüssel ohne Engine ("entwurf@1.09")
gelten ebenfalls für die Draw Things Engine. Schlüssel unbekannter Engines
(aus der Zeit mit einer zweiten Engine) werden beim Lesen ignoriert und beim
nächsten Schreiben verworfen.

Ein Eintrag enthält NUR echte Läufe (Studio-Wanduhr vom Prozessstart bis zum
Ende):

    {"seconds": <gleitendes Mittel der Läufe>, "count": <Zahl der Läufe>,
     "runs": [<letzte Läufe in s>], "last": <letzter Lauf>}

Das gleitende Mittel beginnt mit der ersten Messung, nicht mit dem Richtwert.
Ohne Messung gilt der Richtwert aus der Messtabelle der Engine
(`measured_seconds`), und `estimate()` sagt das ausdrücklich ("Richtwert").

Ältere Einträge (ohne "runs") hatten das Mittel mit dem Richtwert begonnen
(erster Lauf 30 %, Richtwert 70 %). Davon ist nur "last" eine reine Messung:
sie werden darum auf diesen einen Lauf zurückgesetzt.
"""

from __future__ import annotations

from pathlib import Path

from .engine import DRAWTHINGS_ID, PRESETS, REFERENCE_PIXELS, RUN_KIND_SECONDS
from .storage import read_json, write_json

ALPHA = 0.3  # Gewicht der neuesten Messung im exponentiellen Mittel

# Richtwerte bei 1216x896 aus der Messtabelle der Engine (gelten nur ohne eigene Messung)
# Dazu die Läufe mit Eingabebild (Final als Verfeinerung, Bearbeiten, Hochskalieren)
START_SECONDS: dict[str, dict[str, float]] = {
    DRAWTHINGS_ID: {**{key: float(p["measured_seconds"]) for key, p in PRESETS.items()}, **RUN_KIND_SECONDS},
}


def megapixels(width: int, height: int) -> float:
    return round(width * height / 1_000_000, 2)


def timing_key(preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID) -> str:
    return f"{engine}:{preset}@{megapixels(width, height):.2f}"


def _split_key(key: str) -> tuple[str, str, float] | None:
    engine, sep, rest = key.rpartition(":")
    if not sep:
        engine = DRAWTHINGS_ID
    preset, _, mp = rest.partition("@")
    try:
        return engine, preset, float(mp)
    except ValueError:
        return None


MAX_RUNS = 20  # so viele einzelne Läufe je Schlüssel bleiben gespeichert
SOURCE_MEASURED = "gemessen"
SOURCE_GUIDE = "Richtwert"


def _seconds(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if v > 1 else None


def _clean_entry(entry: dict) -> dict | None:
    """Eintrag aus der Datei prüfen; alte Einträge auf ihre letzte echte Messung setzen."""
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
        # Alte Schlüssel ohne Engine gehören zur Draw Things Engine; Schlüssel
        # unbekannter Engines fallen weg (beim nächsten Schreiben auch aus der Datei)
        self.data: dict[str, dict] = {}
        for key, entry in data.items():
            parts = _split_key(key)
            if not isinstance(entry, dict) or parts is None or parts[0] not in START_SECONDS:
                continue
            clean = _clean_entry(entry)
            if clean is None:
                continue
            new_key = key if ":" in key else f"{DRAWTHINGS_ID}:{key}"
            self.data.setdefault(new_key, clean)

    def start_value(self, preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID) -> float:
        """Richtwert aus der Messtabelle der Engine, skaliert mit der Pixelzahl."""
        table = START_SECONDS.get(engine) or START_SECONDS[DRAWTHINGS_ID]
        base = table.get(preset) or float(PRESETS[preset]["measured_seconds"] if preset in PRESETS else 60.0)
        return base * (width * height) / REFERENCE_PIXELS

    def _scaled(self, preset: str, width: int, height: int, engine: str) -> float | None:
        """Andere Größen desselben Presets (gleiche Engine) gemessen: Sekunden pro Megapixel."""
        rates = []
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
        """Erwartete Dauer für die Fortschrittsanzeige (gemessen, sonst Richtwert)."""
        entry = self.data.get(timing_key(preset, width, height, engine))
        if entry:
            return float(entry["seconds"])
        scaled = self._scaled(preset, width, height, engine)
        if scaled is not None:
            return scaled
        return self.start_value(preset, width, height, engine)

    def estimate(self, preset: str, width: int, height: int, engine: str = DRAWTHINGS_ID) -> dict:
        """Für die Anzeige der Schätzung: {seconds, count, source}.

        "gemessen" nur, wenn genau diese Größe mit dieser Engine schon gelaufen ist
        (count = Zahl der Läufe). Sonst "Richtwert" mit count 0: hochgerechnet aus
        anderen Größen oder aus der Messtabelle der Engine.
        """
        entry = self.data.get(timing_key(preset, width, height, engine))
        if entry:
            return {"seconds": round(float(entry["seconds"])), "count": int(entry["count"]),
                    "source": SOURCE_MEASURED}
        return {"seconds": round(self.expected(preset, width, height, engine)), "count": 0,
                "source": SOURCE_GUIDE}

    def record(self, preset: str, width: int, height: int, seconds: float, engine: str = DRAWTHINGS_ID) -> float:
        if seconds <= 1:
            return self.expected(preset, width, height, engine)
        key = timing_key(preset, width, height, engine)
        entry = self.data.get(key)
        if entry:
            value = ALPHA * seconds + (1 - ALPHA) * float(entry["seconds"])
            runs = [*entry["runs"], round(seconds, 2)][-MAX_RUNS:]
            count = int(entry["count"]) + 1
        else:
            value = seconds  # erste Messung: kein Richtwert im Mittel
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


# ---- Wärme: Dauerleistung des lüfterlosen Air ------------------------------------
WAERME_ALPHA = 0.3  # Gewicht des neuesten Laufs
WAERME_MIN_SAMPLING = 120.0  # erst ab 2 min Sampling ist die Drosselung voll da (Labor l)
WAERME_MIN_STEPS = 12
WAERME_FACTOR_RANGE = (1.0, 3.0)


class Waerme:
    """Gelernter Drosselfaktor F = (s/Schritt am Ende langer Läufe) / (s/Schritt am Anfang).

    Datei `daten/waerme.json`: {"faktor", "laeufe", "dauer_s_pro_schritt", "start_s_pro_schritt"}.
    Ohne langen Lauf gilt der Laborwert (1,8). Kurze Läufe (Entwürfe, Verfeinern mit ~10
    Schritten) drosseln kaum und zählen nicht.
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
        """Einen fertigen Lauf einrechnen. True, wenn er gezählt hat."""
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
