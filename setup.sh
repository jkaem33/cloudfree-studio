#!/usr/bin/env bash
# Set up Cloudfree Studio: check the system and the tools, install the dependencies, then
# download the engines and models for this computer from the model catalog and verify them by
# sha256. Safe to run again: anything present is skipped, interrupted downloads resume.
#
#   ./setup.sh                       recommended models for this computer (Mac with 32 GB: ~49 GB)
#   ./setup.sh --models minimal      only the smallest chat model that runs here
#   ./setup.sh --models none         runtime only; choose the models later in the app (Models)
#   ./setup.sh --models ID,ID        exactly these catalog entries (see --list), plus their engines
#   ./setup.sh --no-extras           without helper model, dictation, knowledge and upscaling
#   ./setup.sh --accept-licenses     licenses that need consent (Qwen Image) count as read and accepted
#   ./setup.sh --list                show the catalog for this computer (* = recommended)
#   ./setup.sh --verify              download nothing, verify what is installed (sha256 of every file)
#   ./setup.sh --help                this help
#
# Where: STUDIO_HOME (default ~/Projekte/studio). New installs get data/, media/, models/, engine/;
# an existing install keeps its folders (daten/, medien/, modelle/). The catalog with every file,
# size and sha256 is server/src/studio_server/catalog.json.
# Only setup and downloads started in the app use the network. Studio itself runs offline.
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"
STUDIO_HOME="${STUDIO_HOME:-$HOME/Projekte/studio}"
STUDIO_HOME="${STUDIO_HOME/#\~/$HOME}"
export STUDIO_HOME

EXTRAS=1
VERIFY_ONLY=0
MODELS=""   # empty: recommended for a download, only what is installed for --verify
ACCEPT=0
LIST=0
while [ $# -gt 0 ]; do
  case "$1" in
    --no-extras|--ohne-extras) EXTRAS=0 ;;
    --verify|--pruefen) VERIFY_ONLY=1 ;;
    --models) [ $# -ge 2 ] || { echo "--models needs a value (see ./setup.sh --help)" >&2; exit 2; }; MODELS="$2"; shift ;;
    --models=*) MODELS="${1#--models=}" ;;
    --accept-licenses) ACCEPT=1 ;;
    --list) LIST=1 ;;
    -h|--help|--hilfe) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (see ./setup.sh --help)" >&2; exit 2 ;;
  esac
  shift
done

# ---------------------------------------------------------------- output
if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=; G=; Y=; R=; N=; fi
step() { printf '\n%s==> %s%s\n' "$B" "$1" "$N"; }
ok()      { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
note() { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
fail()  { printf '  %s✗ %s%s\n' "$R" "$1" "$N" >&2; ERRORS=$((ERRORS + 1)); }
die_with() { printf '\n%sError:%s %s\n' "$R" "$N" "$1" >&2; exit 1; }
ERRORS=0

# ---------------------------------------------------------------- 1. system
step "Checking the system"
OS="$(uname -s)"
ARCH="$(uname -m)"
case "$OS" in
  Darwin)
    [ "$ARCH" = "arm64" ] || die_with "Cloudfree Studio needs a Mac with Apple silicon (M1 or later). Intel Macs are not supported."
    MACOS="$(sw_vers -productVersion)"
    [ "${MACOS%%.*}" -ge 14 ] || die_with "macOS 14 (Sonoma) or later required, found: $MACOS."
    ok "macOS $MACOS on Apple silicon"
    RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
    ;;
  Linux)
    ok "Linux ($ARCH)"
    RAM_GB=$(( $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) / 1048576 ))
    note "On Linux, chat runs with llama.cpp (GGUF models). Images, dictation and knowledge need a Mac for now."
    ;;
  *)
    die_with "This script runs on macOS and Linux. On Windows use WSL2 (see docs/INSTALL.md)."
    ;;
esac
if [ "$RAM_GB" -ge 32 ]; then ok "$RAM_GB GB of memory"
else note "$RAM_GB GB of memory: the recommendations pick smaller models (see ./setup.sh --list)."; fi
mkdir -p "$STUDIO_HOME"
FREE_GB=$(df -Pk "$STUDIO_HOME" | awk 'NR==2 {print int($4 / 1048576)}')
ok "$FREE_GB GB free"

# ---------------------------------------------------------------- 2. tools
step "Checking the tools"
missing=0
if [ "$OS" = "Darwin" ]; then
  if xcode-select -p >/dev/null 2>&1; then ok "Xcode Command Line Tools"; else fail "Xcode Command Line Tools missing: xcode-select --install"; missing=1; fi
fi
if command -v uv >/dev/null 2>&1; then ok "uv $(uv --version | cut -d' ' -f2)"; else fail "uv missing: brew install uv (or https://docs.astral.sh/uv/)"; missing=1; fi
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  NODE_MAJOR="$(node --version | sed 's/^v//; s/\..*//')"
  if [ "$NODE_MAJOR" -ge 20 ]; then ok "Node.js $(node --version)"; else fail "Node.js 20 or later required (found $(node --version)): brew install node"; missing=1; fi
else fail "Node.js/npm missing: brew install node (Linux: your package manager or https://nodejs.org)"; missing=1; fi
[ "$missing" = 0 ] || die_with "Please install the missing tools and run ./setup.sh again."

# ---------------------------------------------------------------- 3. dependencies
if [ "$VERIFY_ONLY" = 0 ] && [ "$LIST" = 0 ]; then
  step "Installing dependencies"
  (cd "$REPO/server" && uv sync --frozen) && ok "Python environment (server/.venv)"
  (cd "$REPO/web" && npm ci --no-fund --no-audit --loglevel=error) && ok "Interface: npm packages"
  (cd "$REPO/web" && npm ci --prefix tools/eslint --no-fund --no-audit --loglevel=error) && ok "ESLint (for the checks before each commit)"
  (cd "$REPO/web" && npm run build --silent) >/dev/null && ok "Interface built (server/static)"
  if [ -d "$REPO/.git" ] && [ -x "$REPO/scripts/install-hooks.sh" ]; then
    "$REPO/scripts/install-hooks.sh" >/dev/null && ok "Git hook: checks before every commit"
  fi
elif [ ! -d "$REPO/server/.venv" ]; then
  die_with "The Python environment is missing. Run ./setup.sh first."
fi

# ---------------------------------------------------------------- 4. engines and models
# The catalog decides what fits this computer (server/src/studio_server/catalog.py); the same code
# downloads in the app. Files are fetched only from the catalog hosts and verified by sha256.
# ${@+"$@"}: bash 3.2 (macOS) with set -u treats an empty "$@" as unbound
set --
[ -n "$MODELS" ] && set -- --models "$MODELS"
[ "$EXTRAS" = 0 ] && set -- ${@+"$@"} --no-extras
[ "$VERIFY_ONLY" = 1 ] && set -- ${@+"$@"} --verify
[ "$ACCEPT" = 1 ] && set -- ${@+"$@"} --accept-licenses
[ "$LIST" = 1 ] && set -- --list
status=0
(cd "$REPO/server" && uv run --no-sync --quiet python -m studio_server.model_setup ${@+"$@"}) || status=$?
[ "$LIST" = 1 ] && exit "$status"
if [ "$status" = 2 ]; then exit 2; fi
if [ "$status" != 0 ]; then ERRORS=$((ERRORS + 1)); fi

# ---------------------------------------------------------------- result
echo
if [ "$ERRORS" -gt 0 ]; then
  printf '%sProblems found.%s The messages above say what is missing; running ./setup.sh again resumes downloads.\n' "$R" "$N"
  exit 1
fi
printf '%sDone.%s Data and models are in %s\n\n' "$G" "$N" "$STUDIO_HOME"
if [ "$VERIFY_ONLY" = 0 ]; then
  echo "Start:"
  echo "  ./start.sh                     → http://localhost:8790 in your browser"
  if [ "$OS" = "Darwin" ]; then
    echo "  ./mac-app/build.sh --install   → Mac app \"Cloudfree\" in /Applications (optional)"
  fi
  if [ "$MODELS" = "none" ]; then
    echo
    echo "No models yet: the app suggests models for this computer on first start (Models)."
  fi
  if [ "$STUDIO_HOME" != "$HOME/Projekte/studio" ]; then
    echo
    echo "Important: set STUDIO_HOME=$STUDIO_HOME when starting too (e.g. export it in ~/.zprofile)."
  fi
fi
