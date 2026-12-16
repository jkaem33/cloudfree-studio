#!/usr/bin/env bash
# Neue Version der Bild-Engine prüfen und bei Erfolg freigeben.
#
#   scripts/engine-pruefen.sh v27.0101.0              # Entwurf, Seed 42, gegen die Referenz
#   scripts/engine-pruefen.sh v27.0101.0 --final      # zusätzlich das Final (~4 min)
#   scripts/engine-pruefen.sh v27.0101.0 --freigeben  # bei Erfolg engine/aktuell umschalten
#
# Rechnet mit dem eigenen Rezept von Cloudfree Studio und braucht die GPU: Qwen muss entladen sein,
# kein Bildauftrag darf laufen. Danach Cloudfree Studio neu starten (./start.sh).
set -euo pipefail
cd "$(dirname "$0")/../server"
exec uv run --quiet python -m studio_server.enginepruefung "$@"
