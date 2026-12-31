#!/usr/bin/env bash
# Set up Cloudfree Studio: check the system and the tools, install the dependencies, then
# download the engines and models for this computer from the model catalog and verify them by
# sha256. Safe to run again: anything present is skipped, interrupted downloads resume.
#
#   ./setup.sh                       recommended models for this computer, asks first (Mac with 32 GB: ~42 GB)
#   ./setup.sh --models minimal      only the smallest chat model that runs here
#   ./setup.sh --models none         runtime only; choose the models later in the app (Models)
#   ./setup.sh --models ID,ID        exactly these catalog entries (see --list), plus their engines
#   ./setup.sh --no-extras           without helper model, dictation, knowledge and upscaling
#   ./setup.sh --accept-licenses     all licenses of the chosen models count as read and accepted (see --plan)
#   ./setup.sh --list                show the catalog for this computer (* = recommended)
#   ./setup.sh --verify              download nothing, verify what is installed (sha256 of every file)
#   ./setup.sh --update              update a git install to the latest release (asks first; see below)
#   ./setup.sh --update --tag vX.Y.Z to exactly this release; --yes skips the question
#   ./setup.sh --help                this help
#
# --update: only for a git checkout that sits exactly on a release tag and has no local changes.
# It runs git fetch --tags, checks out the release, then uv sync --frozen, npm ci and the interface
# build. Data, media, models and engines are never touched. Restart Studio afterwards. An update that
# stopped halfway goes on with the same command; the next start finishes it too, or goes back.
#
# Where: STUDIO_HOME (default: macOS ~/Projekte/studio; Linux ~/Projekte/studio if an install is
# already there, else ${XDG_DATA_HOME:-~/.local/share}/cloudfree-studio). New installs get data/,
# media/, models/, engine/; an existing install keeps its folders (daten/, medien/, modelle/).
# The catalog with every file, size and sha256 is server/src/studio_server/catalog.json.
# Only setup and downloads started in the app use the network. Studio itself runs offline.
# Windows: setup.ps1.
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"

# What a Mac gets from Homebrew comes from elsewhere on Linux, where package managers often have an older Node.js
if [ "$(uname -s)" = Darwin ]; then
  UV_HINT="brew install uv (or https://docs.astral.sh/uv/)"
  UV_UPDATE="brew upgrade uv, or uv self update"
  NODE_HINT="brew install node"
else
  UV_HINT="see https://docs.astral.sh/uv/getting-started/installation/"
  UV_UPDATE="uv self update (or, if a package manager installed it, update it there)"
  NODE_HINT="get it from https://nodejs.org/en/download (package managers often have an older version)"
fi

# install.sh puts uv into ~/.local/bin without changing the shell profile, so a new terminal may not find it
if ! command -v uv >/dev/null 2>&1; then
  export PATH="$PATH:${XDG_BIN_HOME:-$HOME/.local/bin}:$HOME/.cargo/bin"
fi

# Default STUDIO_HOME: the same rule as platform_support.default_home(), setup.ps1 and the
# desktop app. Linux keeps ~/Projekte/studio when a 1.0 install lives there.
DEFAULT_HOME="$HOME/Projekte/studio"
if [ "$(uname -s)" = "Linux" ] && [ ! -d "$DEFAULT_HOME/data" ] && [ ! -d "$DEFAULT_HOME/daten" ] \
    && [ ! -d "$DEFAULT_HOME/models" ] && [ ! -d "$DEFAULT_HOME/modelle" ]; then
  XDG_BASE="${XDG_DATA_HOME:-}"
  case "$XDG_BASE" in /*) ;; *) XDG_BASE="$HOME/.local/share" ;; esac  # the XDG spec ignores relative values
  DEFAULT_HOME="$XDG_BASE/cloudfree-studio"
fi
STUDIO_HOME="${STUDIO_HOME:-$DEFAULT_HOME}"
STUDIO_HOME="${STUDIO_HOME/#\~/$HOME}"
export STUDIO_HOME

EXTRAS=1
VERIFY_ONLY=0
MODELS=""   # empty: recommended for a download, only what is installed for --verify
ACCEPT=0
LIST=0
UPDATE=0
UPDATE_TAG=""
ASSUME_YES=0
FINISH=0    # only for start.sh: --update --finish
OTHER_OPTS=0
CALLED_WITH="$*"
while [ $# -gt 0 ]; do
  case "$1" in
    --no-extras|--ohne-extras) EXTRAS=0; OTHER_OPTS=1 ;;
    --verify|--pruefen) VERIFY_ONLY=1; OTHER_OPTS=1 ;;
    --models) [ $# -ge 2 ] || { echo "--models needs a value (see ./setup.sh --help)" >&2; exit 2; }; MODELS="$2"; OTHER_OPTS=1; shift ;;
    --models=*) MODELS="${1#--models=}"; OTHER_OPTS=1 ;;
    --accept-licenses) ACCEPT=1; OTHER_OPTS=1 ;;
    --list) LIST=1; OTHER_OPTS=1 ;;
    --update) UPDATE=1 ;;
    --tag) [ $# -ge 2 ] || { echo "--tag needs a value such as v2.1.0 (see ./setup.sh --help)" >&2; exit 2; }; UPDATE_TAG="$2"; shift ;;
    --tag=*) UPDATE_TAG="${1#--tag=}" ;;
    --yes|-y) ASSUME_YES=1 ;;
    --finish) FINISH=1 ;;
    -h|--help|--hilfe) sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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

# ---------------------------------------------------------------- --update
# Update a git install to a release: the same steps the app's "Update" button runs (the server
# starts `setup.sh --update --tag <tag> --yes` and reads the marker lines below). Nothing else:
# no system checks, no model downloads, and data, media, models, engines, hooks and desktop.json
# stay as they are.
#
# Marker lines on stdout (exact, one per line): "::step fetch|checkout|python|web",
# "::previous <tag>", "::done <tag>", "::uptodate <tag>", "::error <code>".
# Exit codes: 0 updated or already up to date, 2 usage or confirmation needed, 3 local changes,
# 4 not a git checkout / not exactly on a release tag / git missing, 5 fetch failed,
# 6 release tag not found, 7 a dependency or build step failed.
#
# While the files are being exchanged, ".git/studio-update" says so: "<release> <last complete release>".
# With it, the next try does every step again even though the version already fits, and start.sh first runs
# `--update --finish`: that completes the update or goes back to the last complete release. The word "failed"
# behind the two means that it went back; the app shows it.
RELEASE_TAG_RE='^v[0-9]+\.[0-9]+\.[0-9]+$'

marker() { printf '%s\n' "$*"; }
update_fail() {   # update_fail CODE MESSAGE...
  local code="$1"; shift
  printf '%sError:%s %s\n' "$R" "$N" "$*" >&2
  marker "::error $code"
  exit "$code"
}
# Compares two release tags numerically: prints -1, 0 or 1.
version_cmp() {
  local IFS=. i
  # shellcheck disable=SC2086 # split on the dots on purpose
  set -- ${1#v} ${2#v}
  for i in 1 2 3; do
    eval "local x=\${$i} y=\${$((i + 3))}"
    if [ "$((10#$x))" -lt "$((10#$y))" ]; then echo -1; return; fi
    if [ "$((10#$x))" -gt "$((10#$y))" ]; then echo 1; return; fi
  done
  echo 0
}
# uv_too_old TEXT-OF-pyproject.toml: prints "MINIMUM (found VERSION)" if uv is older than required-version asks for.
uv_too_old() {
  local need have
  need="$(printf '%s\n' "$1" | sed -n 's/^required-version = ">=\([0-9.]*\)".*/\1/p')"
  have="$(uv --version 2>/dev/null | sed -n 's/^uv \([0-9]*\.[0-9]*\.[0-9]*\).*/\1/p')"
  [ -n "$need" ] && [ -n "$have" ] || return 0
  case "$need" in *.*.*) ;; *) need="$need.0" ;; esac
  if [ "$(version_cmp "$have" "$need")" = -1 ]; then echo "$need or later required (found $have)"; fi
}
# The highest release tag among the arguments read from stdin (one per line), or nothing.
highest_release() {
  grep -E "$RELEASE_TAG_RE" | sed 's/^v//' | sort -t. -k1,1n -k2,2n -k3,3n | tail -n 1 | sed 's/^/v/'
}

# read_open: is an update not finished? Sets NOTE (the file), OPEN_TARGET, OPEN_PREVIOUS and OPEN (1 = not finished).
read_open() {
  local state=""
  NOTE="$(git -C "$REPO" rev-parse --absolute-git-dir)/studio-update"
  OPEN=0 OPEN_TARGET="" OPEN_PREVIOUS=""
  [ -f "$NOTE" ] || return 0
  read -r OPEN_TARGET OPEN_PREVIOUS state < "$NOTE" || true
  if [[ "$OPEN_TARGET" =~ $RELEASE_TAG_RE && "$OPEN_PREVIOUS" =~ $RELEASE_TAG_RE && -z "$state" ]]; then OPEN=1; fi
}
clean_tree() { [ -z "$(git -C "$REPO" status --porcelain --untracked-files=no 2>/dev/null)" ]; }

# install_release TAG: the files, the packages and the interface of a release. On failure, FAILED says what did not work.
install_release() {
  # refs/tags/, because a local branch may have the same name
  git -C "$REPO" -c advice.detachedHead=false checkout --quiet "refs/tags/$1" \
    || { FAILED="git checkout $1 failed (files in the way are listed above)."; return 3; }
  ok "Checked out $1"
  marker "::step python"
  (cd "$REPO/server" && uv sync --frozen) || { FAILED="uv sync failed (see above)."; return 7; }
  ok "Python environment (server/.venv)"
  marker "::step web"
  (cd "$REPO/web" && npm ci --no-fund --no-audit --loglevel=error) || { FAILED="npm ci failed (see above)."; return 7; }
  (cd "$REPO/web" && npm run build --silent) || { FAILED="Building the interface failed (see above)."; return 7; }
  ok "Interface built (server/static)"
}

# For start.sh, before Studio starts: complete an open update, or go back. Exit code 0: start.sh starts again from the
# beginning; anything else: nothing to do or nothing worked, and Studio starts with what is there.
finish_update() {
  export GIT_TERMINAL_PROMPT=0
  command -v git >/dev/null 2>&1 || return 1
  read_open
  [ "$OPEN" = 1 ] || return 1
  if ! clean_tree || ! git -C "$REPO" tag --points-at HEAD 2>/dev/null | grep -Fx -e "$OPEN_TARGET" -e "$OPEN_PREVIOUS" >/dev/null; then
    rm -f "$NOTE"   # somebody goes on with git: the update is theirs now
    return 1
  fi
  step "Finishing the update to $OPEN_TARGET"
  if install_release "$OPEN_TARGET"; then rm -f "$NOTE"; return 0; fi
  [ "$OPEN_TARGET" != "$OPEN_PREVIOUS" ] || return 7
  note "$FAILED Going back to $OPEN_PREVIOUS."
  install_release "$OPEN_PREVIOUS" || return 7
  printf '%s %s failed\n' "$OPEN_TARGET" "$OPEN_PREVIOUS" > "$NOTE"
}

run_update() {
  export GIT_TERMINAL_PROMPT=0   # never wait for a password prompt (the app has no terminal)
  step "Updating Cloudfree Studio"

  # 1. a git checkout, exactly on a release tag, without local changes
  command -v git >/dev/null 2>&1 || update_fail 4 "git is missing. Install git, or download the new release from https://github.com/jkaem33/cloudfree-studio/releases"
  [ -e "$REPO/.git" ] || update_fail 4 "$REPO is not a git checkout. Download the new release from https://github.com/jkaem33/cloudfree-studio/releases"
  local current previous target cmp answer
  current="$(git -C "$REPO" tag --points-at HEAD 2>/dev/null | highest_release || true)"
  if [ -z "$current" ]; then
    update_fail 4 "this is a development checkout (not exactly on a release tag): update with git yourself."
  fi
  previous="$current"
  read_open
  if [ "$OPEN" = 1 ]; then
    previous="$OPEN_PREVIOUS"   # the last release that was complete
    note "The update to $OPEN_TARGET did not get to its end. This goes on with it."
  fi
  if ! clean_tree; then
    git -C "$REPO" status --short --untracked-files=no >&2 || true
    update_fail 3 "$REPO has local changes (listed above). Commit, stash or undo them first."
  fi
  ok "Installed: $current"
  marker "::previous $previous"

  # 2. fetch the release tags (the only network access of this step)
  marker "::step fetch"
  if ! git -C "$REPO" fetch --quiet --tags origin; then
    # an open update names a release that is already here: going on or back must not depend on the network
    { [ "$OPEN" = 1 ] && [ -n "$UPDATE_TAG" ]; } || update_fail 5 "git fetch failed (offline, or origin is not reachable)."
  fi
  if [ -n "$UPDATE_TAG" ]; then
    target="$UPDATE_TAG"
    git -C "$REPO" rev-parse --quiet --verify "refs/tags/$target^{commit}" >/dev/null 2>&1 \
      || update_fail 6 "release $target was not found in origin."
  else
    target="$(git -C "$REPO" tag --list 'v*' | highest_release || true)"
    [ -n "$target" ] || update_fail 6 "no release tag was found in origin."
    cmp="$(version_cmp "$target" "$current")"
    if [ "$cmp" != 1 ] && [ "$OPEN" = 0 ]; then
      ok "Already up to date ($current is the latest release)."
      marker "::uptodate $current"
      return 0
    fi
  fi
  if [ "$target" = "$current" ] && [ "$OPEN" = 0 ]; then
    ok "Already at $current."
    marker "::uptodate $current"
    return 0
  fi

  # 3. ask (the app passes --yes after its own confirmation)
  if [ "$ASSUME_YES" != 1 ]; then
    if [ ! -t 0 ]; then
      update_fail 2 "update from $current to $target needs a confirmation: run it in a terminal or add --yes."
    fi
    printf '  Update Cloudfree Studio from %s to %s? Chats, images and models are not touched. [y/N] ' "$previous" "$target"
    answer=""
    read -r answer || true
    case "$answer" in
      y|Y|yes|YES|Yes|j|J|ja|Ja) ;;
      *) note "Nothing changed."; marker "::error 2"; exit 2 ;;
    esac
  fi

  # uv refuses an older version only after the checkout, and Studio would then not start
  answer="$(uv_too_old "$(git -C "$REPO" show "refs/tags/$target:server/pyproject.toml" 2>/dev/null || true)")"
  [ -z "$answer" ] || update_fail 7 "uv $answer. Nothing was changed. Update uv first: $UV_UPDATE."

  # 4. the release itself. A checkout that files stand in the way of fails without touching anything.
  marker "::step checkout"
  local code=0
  printf '%s %s\n' "$target" "$previous" > "$NOTE"
  install_release "$target" || code=$?
  if [ "$code" = 3 ]; then
    if [ "$OPEN" = 1 ]; then printf '%s %s\n' "$OPEN_TARGET" "$OPEN_PREVIOUS" > "$NOTE"; else rm -f "$NOTE"; fi
    update_fail 3 "$FAILED"
  fi
  if [ "$code" != 0 ]; then
    update_fail 7 "$FAILED Try again with ./setup.sh --update --tag $target --yes. To go back: ./setup.sh --update --tag $previous --yes"
  fi
  rm -f "$NOTE"

  marker "::done $target"
  printf '\n%sUpdated to %s.%s Restart Cloudfree Studio to use it (./start.sh, or quit and open the app).\n' "$G" "$target" "$N"
  return 0
}

if [ "$UPDATE" = 1 ]; then
  [ "$OTHER_OPTS" = 0 ] || { echo "--update cannot be combined with other setup options (see ./setup.sh --help)" >&2; exit 2; }
  if [ -n "$UPDATE_TAG" ] && ! [[ "$UPDATE_TAG" =~ $RELEASE_TAG_RE ]]; then
    echo "--tag needs a release tag such as v2.1.0 (got: $UPDATE_TAG)" >&2; marker "::error 2"; exit 2
  fi
  # One line on purpose: bash has read it completely before git checkout replaces this file.
  if [ "$FINISH" = 1 ]; then finish_update; exit $?; else run_update; exit $?; fi
elif [ -n "$UPDATE_TAG" ] || [ "$ASSUME_YES" = 1 ] || [ "$FINISH" = 1 ]; then
  echo "--tag and --yes only work together with --update (see ./setup.sh --help)" >&2; exit 2
fi

# ---------------------------------------------------------------- 1. system
step "Checking the system"
OS="$(uname -s)"
ARCH="$(uname -m)"
case "$OS" in
  Darwin)
    if [ "$ARCH" != "arm64" ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then
      die_with "This terminal runs in Intel mode (Rosetta) on a Mac with Apple silicon. Open a terminal without Rosetta and run this again."
    fi
    MACOS="$(sw_vers -productVersion)"
    [ "${MACOS%%.*}" -ge 14 ] || die_with "macOS 14 (Sonoma) or later required, found: $MACOS."
    if [ "$ARCH" = "arm64" ]; then ok "macOS $MACOS on Apple silicon"
    else
      ok "macOS $MACOS on an Intel processor"
      note "On an Intel Mac everything runs on the processor: small chat models are usable, one image takes minutes."
      [ "${MACOS%%.*}" -ge 26 ] || note "Images and video need macOS 26 on an Intel Mac. Chat, knowledge and dictation work with this version."
    fi
    [ "$ARCH" != "arm64" ] || [ "${MACOS%%.*}" -ge 15 ] || echo "  Note: one library (OpenCV) has no ready-made package for macOS 14. It is built here, which takes long and may fail. macOS 15 avoids that."
    RAM_GB=$(( ($(sysctl -n hw.memsize) + 536870912) / 1073741824 ))
    ;;
  Linux)
    ok "Linux ($ARCH)"
    RAM_GB=$(( ($(awk '/^MemTotal:/ {print $2}' /proc/meminfo) + 524288) / 1048576 ))   # the system reports a little less than is built in
    case "$ARCH" in
      x86_64|amd64)
        note "On Linux, chat and knowledge run on llama.cpp, images on stable-diffusion.cpp and dictation on the processor."
        note "NVIDIA cards with driver 570 or later use CUDA for the chat; the CUDA libraries come with the engine. Other cards, and all images, use the Vulkan builds (they need libvulkan1 and a GPU driver). The stable-diffusion.cpp builds probably need glibc 2.38 or later (Ubuntu 24.04+, Debian 13+, Fedora 40+); check with: ldd --version"
        ;;
      *) note "On Linux $ARCH, everything runs on the processor: small chat models are usable, one image takes minutes. The image engine probably needs glibc 2.38 or later (Ubuntu 24.04+, Debian 13+, Fedora 40+)." ;;
    esac
    ;;
  MINGW*|MSYS*|CYGWIN*)
    die_with "On Windows run setup.ps1 in PowerShell: powershell -ExecutionPolicy Bypass -File .\\setup.ps1 (see docs/INSTALL.md)."
    ;;
  *)
    die_with "This script runs on macOS and Linux. On Windows use setup.ps1 (see docs/INSTALL.md)."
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
if command -v uv >/dev/null 2>&1; then
  UV_OLD="$(uv_too_old "$(cat "$REPO/server/pyproject.toml")")"
  if [ -z "$UV_OLD" ]; then ok "uv $(uv --version | cut -d' ' -f2)"; else fail "uv $UV_OLD: $UV_UPDATE"; missing=1; fi
else fail "uv missing: $UV_HINT"; missing=1; fi
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  NODE_MAJOR="$(node --version | sed 's/^v//; s/\..*//')"
  if [ "$NODE_MAJOR" -ge 20 ]; then ok "Node.js $(node --version)"; else fail "Node.js 20 or later required (found $(node --version)): $NODE_HINT"; missing=1; fi
else fail "Node.js 20 or later missing: $NODE_HINT"; missing=1; fi
if [ "$missing" != 0 ]; then
  again="./setup.sh${CALLED_WITH:+ $CALLED_WITH}"
  [ "$STUDIO_HOME" = "$DEFAULT_HOME" ] || again="STUDIO_HOME=\"$STUDIO_HOME\" $again"
  die_with "Please install the missing tools. Then open a new terminal and run: cd \"$REPO\" && $again"
fi

# ---------------------------------------------------------------- 3. dependencies
if [ "$VERIFY_ONLY" = 0 ] && [ "$LIST" = 0 ]; then
  step "Installing dependencies"
  again="Check the internet connection, then run this again: it goes on where it stopped."
  (cd "$REPO/server" && uv sync --frozen) || die_with "uv sync failed (see above). $again"
  ok "Python environment (server/.venv)"
  (cd "$REPO/web" && npm ci --no-fund --no-audit --loglevel=error) || die_with "npm ci failed (see above). $again"
  ok "Interface: npm packages"
  (cd "$REPO/web" && npm ci --prefix tools/eslint --no-fund --no-audit --loglevel=error) && ok "ESLint (for the checks before each commit)"
  (cd "$REPO/web" && npm run build --silent) >/dev/null || die_with "Building the interface failed (see above)."
  ok "Interface built (server/static)"
  if [ -d "$REPO/.git" ]; then rm -f "$REPO/.git/studio-update"; fi   # everything an open update still had to do is done
  if [ -d "$REPO/.git" ] && [ -x "$REPO/scripts/install-hooks.sh" ]; then
    "$REPO/scripts/install-hooks.sh" >/dev/null && ok "Git hook: checks before every commit"
  fi
  if [ "$OS" = "Linux" ]; then
    # Pointer for the desktop app: which repo, which port (other keys of the file are kept)
    (cd "$REPO/server" && uv run --no-sync --quiet python - "$STUDIO_HOME/desktop.json" "$REPO" "${STUDIO_PORT:-}" <<'PY'
import json, sys
from pathlib import Path

target, repo, env_port = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
try:
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    data = data if isinstance(data, dict) else {}
except (OSError, ValueError):
    data = {}
port = int(env_port) if env_port.isdigit() and int(env_port) > 0 else data.get("port")
data["repo"] = repo
data["port"] = port if isinstance(port, int) and port > 0 else 8790
target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
    ) && ok "Desktop app pointer: $STUDIO_HOME/desktop.json"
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
  own_home=0
  [ "${STUDIO_HOME%/}" = "$DEFAULT_HOME" ] || own_home=1
  echo "Start:"
  if [ "$own_home" = 0 ]; then echo "  ./start.sh                     → http://localhost:${STUDIO_PORT:-8790} in your browser"
  else echo "  STUDIO_HOME=\"$STUDIO_HOME\" ./start.sh   → http://localhost:${STUDIO_PORT:-8790} in your browser"; fi
  if [ "$OS" = "Darwin" ]; then
    echo "  ./mac-app/build.sh --install   → Mac app \"Cloudfree\" in /Applications (optional)"
  else
    echo "  or the desktop app (AppImage or .deb from the GitHub release, see docs/INSTALL.md)"
  fi
  if [ "$MODELS" = "none" ]; then
    echo
    echo "No models yet: the app suggests models for this computer on first start (Models)."
  fi
  if [ "$own_home" = 1 ]; then
    case "$OS" in Darwin) profile="~/.zprofile" ;; *) profile="~/.bashrc" ;; esac
    echo
    echo "Without STUDIO_HOME, Studio starts empty in $DEFAULT_HOME. To set it for good, add this line to $profile:"
    echo "  export STUDIO_HOME=\"$STUDIO_HOME\""
  fi
fi
