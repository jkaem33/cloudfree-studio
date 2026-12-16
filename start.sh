#!/usr/bin/env bash
# Start Cloudfree Studio: build the interface if needed, then the server.
# Cloudfree Studio runs only on this Mac (http://localhost:8790, bound to
# 127.0.0.1 and ::1), without a login. It prints the address and the state of
# the image engine (Draw Things engine). The Draw Things app is not needed.
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"

if ! command -v uv >/dev/null 2>&1; then
  echo "Error: 'uv' is missing. Install it with: brew install uv (or run ./setup.sh)" >&2
  exit 1
fi

# ---- Frontend (web/ -> server/static) ------------------------------------
if [ -f "$REPO/web/package.json" ]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "Error: 'npm' is missing (install Node.js: brew install node)." >&2
    exit 1
  fi
  if [ ! -d "$REPO/web/node_modules" ]; then
    echo "Installing interface dependencies …"
    (cd "$REPO/web" && npm install --no-fund --no-audit)
  fi
  INDEX="$REPO/server/static/index.html"
  NEEDS_BUILD=0
  if [ ! -f "$INDEX" ]; then
    NEEDS_BUILD=1
  elif [ -n "$(find "$REPO/web" \( -name node_modules -o -path "$REPO/web/tools" \) -prune -o -type f -newer "$INDEX" -print 2>/dev/null | head -n 1)" ]; then
    NEEDS_BUILD=1
  fi
  if [ "$NEEDS_BUILD" = "1" ]; then
    echo "Building the interface …"
    (cd "$REPO/web" && npm run build)
  fi
else
  echo "Note: web/ is missing – only the API runs."
fi

# ---- Image engine (draw-things-cli, runs without the app and offline) ------
# The symlink engine/aktuell ("current") decides which version is used (update path:
# scripts/engine-pruefen.sh). The version number itself lives only in engine.py.
STUDIO_HOME_DIR="${STUDIO_HOME:-$HOME/Projekte/studio}"
ENGINE_BIN="${STUDIO_ENGINE_BIN:-$STUDIO_HOME_DIR/engine/aktuell/draw-things-cli}"
ENGINE_MODELS="${STUDIO_ENGINE_MODELS:-$STUDIO_HOME_DIR/modelle/drawthings}"
if [ -z "${STUDIO_ENGINE_BIN:-}" ] && [ ! -e "$STUDIO_HOME_DIR/engine/aktuell" ]; then
  : # without the symlink the server uses the built-in version and reports its state itself
elif [ ! -f "$ENGINE_BIN" ]; then
  echo "Note: image engine missing ($ENGINE_BIN). Run ./setup.sh" >&2
  echo "      Chat works; image jobs wait until the engine is there (see docs/INSTALL.md)." >&2
elif [ ! -x "$ENGINE_BIN" ]; then
  echo "Note: the image engine is not executable. Fix with: chmod +x \"$ENGINE_BIN\"" >&2
fi
for f in qwen_image_2.1_turbo_i8x.ckpt qwen_image_2.1_i8x.ckpt qwen_3_vl_8b_instruct_i8x.ckpt qwen_image_2.1_vae_f16.ckpt; do
  if [ ! -f "$ENGINE_MODELS/$f" ]; then
    echo "Note: model file missing: $ENGINE_MODELS/$f (run ./setup.sh)" >&2
  fi
done

# ---- Server ---------------------------------------------------------------
cd "$REPO/server"
uv sync --quiet
exec uv run --quiet studio-server
