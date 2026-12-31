#!/usr/bin/env bash
# Start Cloudfree Studio: build the interface if needed, then the server.
# Cloudfree Studio runs only on this computer (http://localhost:8790, bound to
# 127.0.0.1 and ::1), without a login. It prints the address and the state of
# the image engine (Mac: Draw Things engine, the Draw Things app is not needed;
# Linux: stable-diffusion.cpp, reported by the server itself). Windows: start.ps1.
set -euo pipefail

# UTF-8 for Python everywhere (paths and German texts in the terminal)
export PYTHONUTF8=1

cd "$(dirname "$0")"
REPO="$(pwd)"

# install.sh puts uv into ~/.local/bin without changing the shell profile, so a new terminal may not find it
if ! command -v uv >/dev/null 2>&1; then
  export PATH="$PATH:${XDG_BIN_HOME:-$HOME/.local/bin}:$HOME/.cargo/bin"
fi

if ! command -v uv >/dev/null 2>&1; then
  if [ "$(uname -s)" = "Darwin" ]; then
    echo "Error: 'uv' is missing. Install it with: brew install uv (or run ./setup.sh)" >&2
  else
    echo "Error: 'uv' is missing. Install it (see docs/INSTALL.md), then run ./setup.sh" >&2
  fi
  exit 1
fi

# ---- An update that did not get to its end ---------------------------------
# setup.sh leaves this file while it exchanges the files. It completes the update now or goes back to the release before
# it. Then the start script of that release takes over. (The word "failed": it already went back.)
if [ -f "$REPO/.git/studio-update" ] && ! grep -q failed "$REPO/.git/studio-update"; then
  if bash "$REPO/setup.sh" --update --finish; then exec bash "$REPO/start.sh" "$@"; fi
fi

# ---- Frontend (web/ -> server/static) ------------------------------------
if [ -f "$REPO/web/package.json" ]; then
  if ! command -v npm >/dev/null 2>&1; then
    if [ "$(uname -s)" = "Darwin" ]; then
      echo "Error: 'npm' is missing (install Node.js: brew install node)." >&2
    else
      echo "Error: 'npm' is missing (install Node.js 20 or newer, see docs/INSTALL.md)." >&2
    fi
    exit 1
  fi
  INDEX="$REPO/server/static/index.html"
  # npm writes the hidden file at the end of an installation: older than the lock file means that the packages belong
  # to an earlier release (an update that stopped before this step)
  if [ ! -d "$REPO/web/node_modules" ] || [ "$REPO/web/package-lock.json" -nt "$REPO/web/node_modules/.package-lock.json" ]; then
    echo "Installing interface dependencies …"
    if ! (cd "$REPO/web" && npm ci --no-fund --no-audit); then
      [ -f "$INDEX" ] || exit 1
      echo "Note: the packages of the interface could not be installed. Studio starts with the interface it has." >&2
      KEEP_INTERFACE=1
    fi
  fi
  NEEDS_BUILD=0
  if [ ! -f "$INDEX" ]; then
    NEEDS_BUILD=1
  elif [ -n "$(find "$REPO/web" \( -name node_modules -o -path "$REPO/web/tools" \) -prune -o -type f -newer "$INDEX" -print 2>/dev/null | head -n 1)" ]; then
    NEEDS_BUILD=1
  fi
  if [ "$NEEDS_BUILD" = "1" ] && [ -z "${KEEP_INTERFACE:-}" ]; then
    echo "Building the interface …"
    (cd "$REPO/web" && npm run build)
  fi
else
  echo "Note: web/ is missing – only the API runs."
fi

# ---- Python environment and folders ---------------------------------------
cd "$REPO/server"
uv sync --frozen --quiet
# Folder layout as the server sees it: English (models/, engine/current) for new installs,
# German (modelle/, engine/aktuell) for existing ones. config.py decides; we only read it.
# In two steps: a wrong setting ends here with its one sentence instead of further down
STUDIO_PATHS="$(uv run --quiet python -m studio_server.config --shell)"
eval "$STUDIO_PATHS"

# ---- Image engine (draw-things-cli, Mac only, runs without the app and offline) ----
# The symlink engine/current (legacy: engine/aktuell) decides which version is used (update
# path: scripts/verify-engine.sh). The version number itself lives only in engine.py.
# Checked only when the engine or the image model is installed: a chat-only install starts
# without notes. Linux (stable-diffusion.cpp): the server prints the engine state below.
if [ "$(uname -s)" = "Darwin" ]; then
  ENGINE_LINK_PATH="$STUDIO_ENGINE_ROOT/$STUDIO_ENGINE_LINK"
  ENGINE_BIN="${STUDIO_ENGINE_BIN:-$ENGINE_LINK_PATH/draw-things-cli}"
  ENGINE_MODELS="${STUDIO_ENGINE_MODELS:-$STUDIO_MODELS_DIR/drawthings}"
  if [ -z "${STUDIO_ENGINE_BIN:-}" ] && [ ! -e "$ENGINE_LINK_PATH" ]; then
    : # without the symlink the server uses the built-in version and reports its state itself
  elif [ ! -f "$ENGINE_BIN" ]; then
    echo "Note: image engine missing ($ENGINE_BIN). Run ./setup.sh" >&2
    echo "      Chat works; image jobs wait until the engine is there (see docs/INSTALL.md)." >&2
  elif [ ! -x "$ENGINE_BIN" ]; then
    echo "Note: the image engine is not executable. Fix with: chmod +x \"$ENGINE_BIN\"" >&2
  fi
  if [ -d "$ENGINE_MODELS" ]; then
    for f in qwen_image_2.1_turbo_i8x.ckpt qwen_image_2.1_i8x.ckpt qwen_3_vl_8b_instruct_i8x.ckpt qwen_image_2.1_vae_f16.ckpt; do
      if [ ! -f "$ENGINE_MODELS/$f" ]; then
        echo "Note: model file missing: $ENGINE_MODELS/$f (run ./setup.sh or use Models in the app)" >&2
      fi
    done
  fi
fi

# ---- Server ---------------------------------------------------------------
# exec: the server replaces this shell, so SIGINT from the Mac app (or the desktop shell's
# process group signal on Linux) reaches it directly. Its exit code is the script's: 75 means
# "restart requested" (after an update from the app); the Mac app and the desktop app start it
# again, in a terminal start it again yourself.
exec uv run --quiet studio-server
