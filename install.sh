#!/bin/sh
# Cloudfree Studio – one-line install for macOS and Linux (x64 and arm64):
#
#   curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh
#   curl -LsSf https://raw.githubusercontent.com/jkaem33/cloudfree-studio/main/install.sh | sh -s -- --models minimal
#
# What it does, and nothing else:
#   1. checks the system (macOS or Linux, x64 or arm64) and that Node.js 20+ is there (on macOS also the
#      Command Line Tools). If not, it says how to install them and changes nothing;
#   2. installs uv (https://docs.astral.sh/uv/) into ~/.local/bin if it is missing – no admin rights;
#   3. gets the latest release of Cloudfree Studio into STUDIO_HOME/website
#      (git clone if git is there, else the release archive from GitHub);
#   4. runs ./setup.sh with every argument you give it (--models, --no-extras, --accept-licenses, ...);
#      without --models it installs only the runtime and the app's welcome screen recommends the models.
#
# STUDIO_HOME picks the data folder (default: macOS ~/Projekte/studio, Linux ~/.local/share/cloudfree-studio).
# CLOUDFREE_REF picks a tag or branch instead of the latest release (CLOUDFREE_REPO_URL another git source, for CI). Run it again to update an install that
# came from git (it fetches and checks out the new release, and stops if you changed files there).
# Inside a git install, `./setup.sh --update` does the same update without this installer (see docs/INSTALL.md).
set -eu

REPO_SLUG="jkaem33/cloudfree-studio"
say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# Exactly vX.Y.Z, the same rule as setup.sh --update and the app's update check.
is_release() {
    case "$1" in *[!v0-9.]*) return 1 ;; esac   # grep alone would accept a second line
    printf '%s\n' "$1" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'
}

os="$(uname -s)"; arch="$(uname -m)"
case "$os/$arch" in
    Darwin/arm64|Darwin/x86_64) default_home="$HOME/Projekte/studio" ;;
    Linux/x86_64|Linux/amd64|Linux/aarch64|Linux/arm64)
        if [ -d "$HOME/Projekte/studio/website" ]; then default_home="$HOME/Projekte/studio"   # a 1.0 install
        else default_home="${XDG_DATA_HOME:-$HOME/.local/share}/cloudfree-studio"; fi ;;
    Darwin/*|Linux/*) die "Cloudfree Studio needs an x64 or arm64 processor (this one is $arch). See docs/HARDWARE.md." ;;
    *) die "This installer is for macOS and Linux. On Windows run: irm https://raw.githubusercontent.com/$REPO_SLUG/main/install.ps1 | iex" ;;
esac
home="${STUDIO_HOME:-$default_home}"
target="$home/website"

fetch() {   # fetch URL FILE
    if command -v curl >/dev/null 2>&1; then curl -fLsS --retry 3 -o "$2" "$1"
    elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
    else die "neither curl nor wget is available"; fi
}

# 1. what this installer does not bring: said before anything is loaded
missing=""
if [ "$os" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then
    missing="
  Command Line Tools of macOS: xcode-select --install"
fi
node_major="$(node --version 2>/dev/null | sed 's/^v//; s/\..*//')"
case "$node_major" in ''|*[!0-9]*) node_major=0 ;; esac
if [ "$node_major" -lt 20 ] || ! command -v npm >/dev/null 2>&1; then
    if [ "$os" = Darwin ]; then hint="brew install node (or the installer from https://nodejs.org)"
    else hint="from https://nodejs.org/en/download (package managers often have an older version)"; fi
    missing="$missing
  Node.js 20 or later: $hint"
fi
[ -z "$missing" ] || die "something is missing. Nothing was changed yet. Please install:$missing
Then open a new terminal and run the same line again."

# 2. uv
if ! command -v uv >/dev/null 2>&1; then
    say "Installing uv (manages Cloudfree Studio's Python) into ~/.local/bin ..."
    tmp="$(mktemp)"; fetch https://astral.sh/uv/install.sh "$tmp"
    UV_NO_MODIFY_PATH=1 sh "$tmp"; rm -f "$tmp"
    PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$HOME/.cargo/bin:$PATH"; export PATH
    command -v uv >/dev/null 2>&1 || die "uv was installed but is not on PATH; open a new terminal and run this again"
fi

# 3. which release
ref="${CLOUDFREE_REF:-}"
if [ -z "$ref" ]; then
    tmp="$(mktemp)"
    if fetch "https://api.github.com/repos/$REPO_SLUG/releases/latest" "$tmp" 2>/dev/null; then
        ref="$(sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$tmp" | head -n 1)"
    fi
    rm -f "$tmp"
    if [ -n "$ref" ] && ! is_release "$ref"; then
        die "GitHub answered with an unexpected release tag: $ref"
    fi
    [ -n "$ref" ] || die "could not find the latest release on GitHub (offline?). Set CLOUDFREE_REF=main to use the main branch."
fi
say "Cloudfree Studio $ref -> $target"

# 4. get it. A release is always named as refs/tags/..., because a branch may have the same name.
mkdir -p "$home"
source="$ref"
if is_release "$ref"; then source="refs/tags/$ref"; fi
if [ -d "$target/.git" ] && command -v git >/dev/null 2>&1; then
    [ -z "$(git -C "$target" status --porcelain)" ] || die "$target has local changes; commit or stash them first"
    git -C "$target" fetch --quiet --tags origin
    git -C "$target" checkout --quiet "$source"
    case "$ref" in v*) ;; *) git -C "$target" pull --quiet --ff-only origin "$ref" ;; esac
elif [ -e "$target" ]; then
    [ -f "$target/setup.sh" ] || die "$target exists and is not Cloudfree Studio; move it away or set STUDIO_HOME"
    say "Keeping the existing copy in $target (not a git checkout; it is not updated)."
elif command -v git >/dev/null 2>&1; then
    url="${CLOUDFREE_REPO_URL:-https://github.com/$REPO_SLUG.git}"
    if is_release "$ref"; then
        git clone --quiet --depth 1 --no-checkout "$url" "$target"
        if ! { git -C "$target" fetch --quiet --depth 1 origin "$source:$source" &&
               git -C "$target" -c advice.detachedHead=false checkout --quiet "$source"; }; then
            rm -rf "$target"   # just cloned and still without files: the next run starts again
            die "could not get release $ref"
        fi
    else
        git clone --quiet --depth 1 --branch "$ref" "$url" "$target"
    fi
else
    tmp="$(mktemp -d)"
    fetch "https://github.com/$REPO_SLUG/archive/$source.tar.gz" "$tmp/src.tar.gz"
    mkdir -p "$tmp/src" && tar -xzf "$tmp/src.tar.gz" -C "$tmp/src"
    mv "$tmp"/src/* "$target"
    rm -rf "$tmp"
fi

# 5. setup. Without --models only the runtime is installed: the app's welcome screen then recommends models
#    for this computer and downloads them when you click (no surprise download of tens of GB).
cd "$target"
STUDIO_HOME="$home"; export STUDIO_HOME
case " $* " in
    *" --models"*|*" --verify "*|*" --list "*|*" --help "*) ;;
    *) set -- --models none "$@" ;;
esac
# Questions (license consent) need a terminal; with `curl | sh` stdin is the script itself.
if [ -r /dev/tty ] && ( : </dev/tty ) 2>/dev/null; then
    ./setup.sh "$@" </dev/tty
else
    ./setup.sh "$@"
fi
say ""
with=""; [ "${home%/}" = "$default_home" ] || with="STUDIO_HOME=\"$home\" "   # without it, a second, empty Studio would start
say "Start Cloudfree Studio:  cd \"$target\" && $with./start.sh   (then open http://localhost:${STUDIO_PORT:-8790})"
case "$os" in Darwin) say "Mac app (optional):      ./mac-app/build.sh --install" ;; esac
if [ -d "$target/.git" ]; then
    say "Update later:            ./setup.sh --update   (or Settings > About & updates in the app)"
fi
