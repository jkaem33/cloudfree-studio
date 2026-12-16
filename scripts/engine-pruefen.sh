#!/usr/bin/env bash
# Check a new version of the image engine and release it on success ("pruefen" = check).
#
#   scripts/engine-pruefen.sh v27.0101.0              # draft, seed 42, against the reference
#   scripts/engine-pruefen.sh v27.0101.0 --final      # also the final (~4 min)
#   scripts/engine-pruefen.sh v27.0101.0 --freigeben  # on success switch engine/aktuell ("release")
#
# Renders with Cloudfree Studio's own recipe and needs the GPU: Qwen must be unloaded and no image
# job may run. Restart Cloudfree Studio afterwards (./start.sh).
set -euo pipefail
cd "$(dirname "$0")/../server"
exec uv run --quiet python -m studio_server.enginepruefung "$@"
