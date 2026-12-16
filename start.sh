#!/usr/bin/env bash
# Cloudfree Studio starten: Frontend bei Bedarf bauen, dann den Server.
# Cloudfree Studio läuft nur auf diesem Mac (http://localhost:8790, gebunden an
# 127.0.0.1 und ::1), ohne Login. Ausgegeben werden die Adresse und der Stand
# der Bild-Engine (Draw Things Engine). Die Draw-Things-App wird nicht gebraucht.
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"

if ! command -v uv >/dev/null 2>&1; then
  echo "Fehler: 'uv' fehlt. Installieren mit: brew install uv" >&2
  exit 1
fi

# ---- Frontend (web/ -> server/static) ------------------------------------
if [ -f "$REPO/web/package.json" ]; then
  if ! command -v npm >/dev/null 2>&1; then
    echo "Fehler: 'npm' fehlt (Node.js installieren)." >&2
    exit 1
  fi
  if [ ! -d "$REPO/web/node_modules" ]; then
    echo "Installiere Frontend-Abhängigkeiten …"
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
    echo "Baue Frontend …"
    (cd "$REPO/web" && npm run build)
  fi
else
  echo "Hinweis: web/ fehlt noch – es läuft nur die API."
fi

# ---- Bild-Engine (draw-things-cli, läuft ohne App und offline) -----------
# Welche Version gilt, bestimmt der Symlink engine/aktuell (Update-Weg:
# scripts/engine-pruefen.sh). Die Versionsnummer selbst steht nur in engine.py.
STUDIO_HOME_DIR="${STUDIO_HOME:-$HOME/Projekte/studio}"
ENGINE_BIN="${STUDIO_ENGINE_BIN:-$STUDIO_HOME_DIR/engine/aktuell/draw-things-cli}"
ENGINE_MODELS="${STUDIO_ENGINE_MODELS:-$STUDIO_HOME_DIR/modelle/drawthings}"
if [ -z "${STUDIO_ENGINE_BIN:-}" ] && [ ! -e "$STUDIO_HOME_DIR/engine/aktuell" ]; then
  : # ohne Symlink nimmt der Server die eingebaute Version und meldet ihren Stand selbst
elif [ ! -f "$ENGINE_BIN" ]; then
  echo "Hinweis: Bild-Engine fehlt ($ENGINE_BIN)." >&2
  echo "         Chat funktioniert, Bildaufträge warten, bis die Engine da ist (siehe docs/HANDBUCH.md)." >&2
elif [ ! -x "$ENGINE_BIN" ]; then
  echo "Hinweis: Bild-Engine ist nicht ausführbar. Beheben mit: chmod +x \"$ENGINE_BIN\"" >&2
fi
for f in qwen_image_2.1_turbo_i8x.ckpt qwen_image_2.1_i8x.ckpt qwen_3_vl_8b_instruct_i8x.ckpt qwen_image_2.1_vae_f16.ckpt; do
  if [ ! -f "$ENGINE_MODELS/$f" ]; then
    echo "Hinweis: Modelldatei fehlt: $ENGINE_MODELS/$f" >&2
  fi
done

# ---- Server ---------------------------------------------------------------
cd "$REPO/server"
uv sync --quiet
exec uv run --quiet studio-server
