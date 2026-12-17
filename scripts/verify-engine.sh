#!/usr/bin/env bash
# Check a new version of the image engine and release it on success.
#
#   scripts/verify-engine.sh v27.0101.0                 # draft, seed 42, against the reference
#   scripts/verify-engine.sh v27.0101.0 --final         # also the final (~4 min)
#   scripts/verify-engine.sh v27.0101.0 --final-only    # only the final
#   scripts/verify-engine.sh v27.0101.0 --release       # on success switch engine/current (engine/aktuell)
#   scripts/verify-engine.sh v26.1128.0 --make-reference --release   # new reference, approved version only
#
# The German flags (--freigeben, --nur-final, --trotzdem, --referenz-anlegen) still work.
# Renders with Cloudfree Studio's own recipe and needs the GPU: Qwen must be unloaded and no image
# job may run. Restart Cloudfree Studio afterwards (./start.sh).
set -euo pipefail
cd "$(dirname "$0")/../server"
exec uv run --quiet python -m studio_server.engine_check "$@"
