#!/usr/bin/env bash
# Cloudfree Studio einrichten: Werkzeuge prüfen, Abhängigkeiten installieren, Bild-Engine und Modelle
# laden und per sha256 prüfen. Lässt sich gefahrlos wiederholen: Vorhandenes und Geprüftes wird übersprungen,
# abgebrochene Downloads werden fortgesetzt.
#
#   ./setup.sh                 alles einrichten (~55 GB Download beim ersten Mal)
#   ./setup.sh --ohne-extras   nur Chat und Bild (ohne Helfer-Modell, Diktat, Wissen, Hochskalieren)
#   ./setup.sh --pruefen       nichts laden, nur prüfen, was da ist (sha256 aller Modelldateien)
#   ./setup.sh --hilfe         diese Hilfe
#
# Wohin: STUDIO_HOME (Standard ~/Projekte/studio) bekommt engine/, modelle/, daten/, medien/.
# Netz braucht nur dieses Skript. Cloudfree Studio selbst läuft danach komplett offline.
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"
STUDIO_HOME="${STUDIO_HOME:-$HOME/Projekte/studio}"
STUDIO_HOME="${STUDIO_HOME/#\~/$HOME}"
MODELLE="$STUDIO_HOME/modelle"
ENGINE_VERSION="v26.1128.0"
ENGINE_SHA256="6e29cdde08ccd07d29b429caf09d5178a5b3d4db30253a680c74ba95f76cc2b3"
ENGINE_URL="https://github.com/drawthingsai/draw-things-community/releases/download/$ENGINE_VERSION/draw-things-cli"
DT_URL="https://static.libnnc.org"

EXTRAS=1
NUR_PRUEFEN=0
for arg in "$@"; do
  case "$arg" in
    --ohne-extras) EXTRAS=0 ;;
    --pruefen) NUR_PRUEFEN=1 ;;
    -h|--hilfe|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unbekannte Option: $arg (siehe ./setup.sh --hilfe)" >&2; exit 2 ;;
  esac
done

# ---------------------------------------------------------------- Ausgabe
if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=; G=; Y=; R=; N=; fi
schritt() { printf '\n%s==> %s%s\n' "$B" "$1" "$N"; }
ok()      { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
hinweis() { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
fehler()  { printf '  %s✗ %s%s\n' "$R" "$1" "$N" >&2; FEHLER=$((FEHLER + 1)); }
abbruch() { printf '\n%sFehler:%s %s\n' "$R" "$N" "$1" >&2; exit 1; }
FEHLER=0

# ---------------------------------------------------------------- Modelle (Quelle, Revision, Datei, Größe, sha256)
# Hugging Face: Repo@Revision → Ordner in modelle/. Geprüft werden die Gewichtsdateien.
HF_PFLICHT=(
  "mlx-community/Qwen3.6-35B-A3B-4bit|38740b847e4cb78f352aba30aa41c76e08e6eb46|Qwen3.6-35B-A3B-4bit"
)
HF_EXTRAS=(
  "mlx-community/Qwen3.5-4B-4bit|0e7ffd5c629ef7719d4cbc04069232580bfa9d9c|Qwen3.5-4B-4bit"
  "mlx-community/whisper-large-v3-turbo-q4|660c343bbf4e52ac257f0b7d952e5388e6f93bef|whisper-large-v3-turbo-q4"
  "mlx-community/Qwen3-Embedding-0.6B-8bit|407ad2329cd30702720aafe83f74a1ba30fdfbca|Qwen3-Embedding-0.6B-8bit"
)
# Pfad unter modelle/ | Größe in Bytes | sha256
PRUEFSUMMEN_PFLICHT=(
  "Qwen3.6-35B-A3B-4bit/model-00001-of-00004.safetensors|5288196018|09f3e6ecb0b7af6e6a38bc8169a134c821b0924c2679b2bb8f4426ad38d032b8"
  "Qwen3.6-35B-A3B-4bit/model-00002-of-00004.safetensors|5368472749|31dcdb1c49eebdb1505bd14e3cb33f9cf900bd2546b638f2464694ae763a033f"
  "Qwen3.6-35B-A3B-4bit/model-00003-of-00004.safetensors|5368324139|3e66de06a1f03dade16a612a368cfce4a4c9caa4efd7d28185454384082cec03"
  "Qwen3.6-35B-A3B-4bit/model-00004-of-00004.safetensors|4377211365|a5d0cf03519c26f8b506df6b0ba60526e5c08c8cea22d0c21ce92950e58a5422"
)
PRUEFSUMMEN_EXTRAS=(
  "Qwen3.5-4B-4bit/model.safetensors|3034300695|5fb9acd0246866381cf8c5c354c6db1019f6498eec4ccb4f5edcc71ffeacb2db"
  "whisper-large-v3-turbo-q4/weights.npz|463664664|862bbc832b05f3f4ec19dd632b701d61a6d3f5c7906360a10d72a79870642a80"
  "Qwen3-Embedding-0.6B-8bit/model.safetensors|633152041|fe956e8d346b4f08215a3cfc48a874354f900c20a59e965b75df0d9d77c54b28"
)
# Draw-Things-Modelle: direkt vom Modell-Server der Engine (static.libnnc.org)
DT_PFLICHT=(
  "qwen_image_2.1_turbo_i8x.ckpt|7174447104|4957916ad1667db7a8fed7c9481fe39c17f4f6e8ffaba31fcf4c55e503f684d3"
  "qwen_image_2.1_i8x.ckpt|7174447104|28a7b9509a9d136fa61b94a4fbe5c042eecac3141d3d0cb9d049a777b82d4b70"
  "qwen_3_vl_8b_instruct_i8x.ckpt|8778221824|1eaaa773bbcaa47bebd1ad21e8281d4eb44186f26c8e9b895dfe94f041227558"
  "qwen_image_2.1_vae_f16.ckpt|662470656|d14e579a446b7a2d08284987e10f9283d7b424cf208a7ed01019ce03148db332"
)
DT_EXTRAS=(
  "realesrgan_x2plus_f16.ckpt|33710080|98ce77870b5ca059ec004fe8572182dc67ac8d6a2bba8a938df0ba44fbaccc66"
  "realesrgan_x4plus_f16.ckpt|33697792|3db00086d999e590e313dbf45f0701cdf0e3bca3a66a201a3078423501cb58fd"
)

# ---------------------------------------------------------------- Hilfsfunktionen
groesse() { stat -f %z "$1" 2>/dev/null || echo 0; }
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
gb() { awk -v b="$1" 'BEGIN { if (b >= 1e9) printf "%.1f GB", b / 1e9; else printf "%d MB", b / 1e6 }'; }

# Prüft eine Datei: Größe immer, sha256 nur mit --pruefen oder direkt nach einem Download.
datei_ok() { # pfad groesse sha256 [voll]
  local pfad="$1" soll_groesse="$2" soll_sha="$3" voll="${4:-$NUR_PRUEFEN}"
  [ -f "$pfad" ] || return 1
  [ "$(groesse "$pfad")" = "$soll_groesse" ] || return 1
  if [ "$voll" = 1 ]; then [ "$(sha "$pfad")" = "$soll_sha" ] || return 2; fi
  return 0
}

laden() { # url ziel groesse sha256 – mit Fortsetzen, danach sha256-Prüfung
  local url="$1" ziel="$2" soll_groesse="$3" soll_sha="$4" teil="$2.teil"
  mkdir -p "$(dirname "$ziel")"
  echo "    lade $(basename "$ziel") ($(gb "$soll_groesse")) …"
  curl -fL --retry 5 --retry-delay 3 -C - --progress-bar -o "$teil" "$url" || { fehler "Download fehlgeschlagen: $url"; return 1; }
  if [ "$(groesse "$teil")" != "$soll_groesse" ] || [ "$(sha "$teil")" != "$soll_sha" ]; then
    mv "$teil" "$teil.kaputt-$(date +%s)"
    fehler "Prüfsumme stimmt nicht: $(basename "$ziel") (Datei als .kaputt-… beiseitegelegt)"
    return 1
  fi
  mv "$teil" "$ziel"
  ok "$(basename "$ziel") geprüft"
}

# ---------------------------------------------------------------- 1. System
schritt "System prüfen"
[ "$(uname -s)" = "Darwin" ] || abbruch "Cloudfree Studio läuft nur auf macOS."
[ "$(uname -m)" = "arm64" ] || abbruch "Cloudfree Studio braucht einen Mac mit Apple Silicon (M1 oder neuer). MLX läuft nicht auf Intel."
MACOS="$(sw_vers -productVersion)"
[ "${MACOS%%.*}" -ge 14 ] || abbruch "macOS 14 (Sonoma) oder neuer nötig, gefunden: $MACOS."
ok "macOS $MACOS auf Apple Silicon"
RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
if [ "$RAM_GB" -ge 32 ]; then ok "$RAM_GB GB Arbeitsspeicher"
else hinweis "$RAM_GB GB Arbeitsspeicher: Qwen3.6 (~20 GB) und das Bildmodell brauchen 32 GB. Mit weniger lädt Studio, aber die Modelle passen nicht."; fi
mkdir -p "$STUDIO_HOME"
FREI_GB=$(df -g "$STUDIO_HOME" | awk 'NR==2 {print $4}')
if [ "$NUR_PRUEFEN" = 0 ] && [ "$FREI_GB" -lt 60 ]; then
  hinweis "Nur $FREI_GB GB frei auf dem Ziel-Laufwerk; beim ersten Einrichten werden bis zu ~55 GB geladen."
else ok "$FREI_GB GB frei"; fi

# ---------------------------------------------------------------- 2. Werkzeuge
schritt "Werkzeuge prüfen"
fehlt=0
if xcode-select -p >/dev/null 2>&1; then ok "Xcode Command Line Tools"; else fehler "Xcode Command Line Tools fehlen: xcode-select --install"; fehlt=1; fi
if command -v uv >/dev/null 2>&1; then ok "uv $(uv --version | cut -d' ' -f2)"; else fehler "uv fehlt: brew install uv (oder https://docs.astral.sh/uv/)"; fehlt=1; fi
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  NODE_MAJOR="$(node --version | sed 's/^v//; s/\..*//')"
  if [ "$NODE_MAJOR" -ge 20 ]; then ok "Node.js $(node --version)"; else fehler "Node.js 20 oder neuer nötig (gefunden $(node --version)): brew install node"; fehlt=1; fi
else fehler "Node.js/npm fehlt: brew install node"; fehlt=1; fi
for t in curl shasum; do command -v "$t" >/dev/null 2>&1 || { fehler "$t fehlt"; fehlt=1; }; done
[ "$fehlt" = 0 ] || abbruch "Bitte die fehlenden Werkzeuge installieren und ./setup.sh erneut starten."

# ---------------------------------------------------------------- 3. Abhängigkeiten
if [ "$NUR_PRUEFEN" = 0 ]; then
  schritt "Abhängigkeiten installieren"
  (cd "$REPO/server" && uv sync --frozen) && ok "Python-Umgebung (server/.venv)"
  (cd "$REPO/web" && npm ci --no-fund --no-audit --loglevel=error) && ok "Oberfläche: npm-Pakete"
  (cd "$REPO/web" && npm run build --silent) >/dev/null && ok "Oberfläche gebaut (server/static)"
  if [ -d "$REPO/.git" ] && [ -x "$REPO/scripts/install-hooks.sh" ]; then
    "$REPO/scripts/install-hooks.sh" >/dev/null && ok "Git-Hook für Tests vor jedem Commit"
  fi
fi

mkdir -p "$STUDIO_HOME/daten" "$STUDIO_HOME/medien" "$MODELLE/drawthings" "$STUDIO_HOME/engine"

# ---------------------------------------------------------------- 4. Bild-Engine
schritt "Bild-Engine (draw-things-cli $ENGINE_VERSION)"
ENGINE="$STUDIO_HOME/engine/$ENGINE_VERSION/draw-things-cli"
if [ -f "$ENGINE" ] && [ "$(sha "$ENGINE")" = "$ENGINE_SHA256" ]; then
  ok "vorhanden und geprüft"
elif [ "$NUR_PRUEFEN" = 1 ]; then
  fehler "fehlt oder Prüfsumme falsch: $ENGINE"
else
  laden "$ENGINE_URL" "$ENGINE" 294499360 "$ENGINE_SHA256" && chmod +x "$ENGINE"
fi
[ -f "$ENGINE" ] && ln -sfn "$ENGINE_VERSION" "$STUDIO_HOME/engine/aktuell"

# ---------------------------------------------------------------- 5. Modelle
pruefe_liste() { # Einträge "pfad|groesse|sha"; $2 = Basisordner; $3 = URL-Basis oder leer
  local basis="$2" url="$3" eintrag pfad soll_groesse soll_sha status
  local -a liste=("${!1}")
  for eintrag in "${liste[@]}"; do
    IFS='|' read -r pfad soll_groesse soll_sha <<<"$eintrag"
    status=0; datei_ok "$basis/$pfad" "$soll_groesse" "$soll_sha" || status=$?
    if [ "$status" = 0 ]; then ok "$pfad"; continue; fi
    if [ "$status" = 2 ]; then fehler "$pfad: Prüfsumme falsch"; continue; fi
    if [ "$NUR_PRUEFEN" = 1 ] || [ -z "$url" ]; then fehler "$pfad fehlt oder ist unvollständig"; continue; fi
    laden "$url/$pfad" "$basis/$pfad" "$soll_groesse" "$soll_sha" || true
  done
}

hf_laden() { # Einträge "repo|revision|ordner"
  local -a liste=("${!1}") eintrag repo rev ordner
  for eintrag in "${liste[@]}"; do
    IFS='|' read -r repo rev ordner <<<"$eintrag"
    echo "    $repo @ ${rev:0:12} → modelle/$ordner"
    (cd "$REPO/server" && HF_HUB_OFFLINE=0 HF_HUB_DISABLE_TELEMETRY=1 \
      uv run --quiet hf download "$repo" --revision "$rev" --local-dir "$MODELLE/$ordner" >/dev/null) \
      || fehler "Download fehlgeschlagen: $repo"
  done
}

schritt "Textmodell Qwen3.6 (Chat, ~20 GB)"
if [ "$NUR_PRUEFEN" = 0 ]; then
  ALLES_DA=1; for e in "${PRUEFSUMMEN_PFLICHT[@]}"; do IFS='|' read -r p g s <<<"$e"; datei_ok "$MODELLE/$p" "$g" "$s" 0 || ALLES_DA=0; done
  [ "$ALLES_DA" = 1 ] || hf_laden HF_PFLICHT[@]
fi
pruefe_liste PRUEFSUMMEN_PFLICHT[@] "$MODELLE" ""

schritt "Bildmodelle Qwen Image 2.1 (Entwurf und Final, ~24 GB)"
pruefe_liste DT_PFLICHT[@] "$MODELLE/drawthings" "$DT_URL"

if [ "$EXTRAS" = 1 ]; then
  schritt "Extras: Helfer-Modell, Diktat, Wissen, Hochskalieren (~4 GB)"
  if [ "$NUR_PRUEFEN" = 0 ]; then
    ALLES_DA=1; for e in "${PRUEFSUMMEN_EXTRAS[@]}"; do IFS='|' read -r p g s <<<"$e"; datei_ok "$MODELLE/$p" "$g" "$s" 0 || ALLES_DA=0; done
    [ "$ALLES_DA" = 1 ] || hf_laden HF_EXTRAS[@]
  fi
  pruefe_liste PRUEFSUMMEN_EXTRAS[@] "$MODELLE" ""
  pruefe_liste DT_EXTRAS[@] "$MODELLE/drawthings" "$DT_URL"
else
  hinweis "Extras übersprungen (--ohne-extras): Prompt-Helfer, Diktat, Wissen und Hochskalieren bleiben aus."
fi

# ---------------------------------------------------------------- Ergebnis
echo
if [ "$FEHLER" -gt 0 ]; then
  printf '%s%d Problem(e).%s Die Meldungen oben sagen, was fehlt; ./setup.sh erneut starten setzt Downloads fort.\n' "$R" "$FEHLER" "$N"
  exit 1
fi
printf '%sFertig.%s Daten und Modelle liegen in %s\n\n' "$G" "$N" "$STUDIO_HOME"
if [ "$NUR_PRUEFEN" = 0 ]; then
  cat <<EOF
Starten:
  ./start.sh                     → http://localhost:8790 im Browser
  ./mac-app/build.sh --install   → Mac-App „Cloudfree“ unter /Programme (optional)
EOF
  if [ "$STUDIO_HOME" != "$HOME/Projekte/studio" ]; then
    echo
    echo "Wichtig: STUDIO_HOME=$STUDIO_HOME auch beim Starten setzen (z. B. in ~/.zprofile exportieren)."
  fi
fi
