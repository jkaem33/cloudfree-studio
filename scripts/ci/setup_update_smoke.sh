#!/usr/bin/env bash
# Smoke test of `./setup.sh --update` and of the download step of install.sh without network, uv or npm.
#
# Builds a throwaway "origin" (bare repo) and a clone in a temp folder, both holding this repo's
# setup.sh, with two release tags. uv and npm are stubs on PATH that only record their arguments.
# Then it checks the marker lines and exit codes of setup.sh --update:
#   0 updated, 0 already up to date, 2 confirmation needed (no tty, no --yes), 3 local changes,
#   4 not exactly on a release tag / not a git checkout, 6 unknown tag, 7 a build step failed.
# At the end install.sh gets a release from an origin that also has a branch of the same name.
#
# Usage: scripts/ci/setup_update_smoke.sh            (temp folder is removed at the end)
#        SMOKE_WORK=<dir> scripts/ci/setup_update_smoke.sh   (use and keep this folder)
# Runs on Linux and macOS (bash 3.2 or later, git).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SOURCE_REPO="$(cd "$HERE/../.." && pwd)"
SETUP="$SOURCE_REPO/setup.sh"
[ -f "$SETUP" ] || { echo "setup.sh not found at $SETUP" >&2; exit 1; }

if [ -n "${SMOKE_WORK:-}" ]; then
  WORK="$SMOKE_WORK"
  mkdir -p "$WORK"
  [ -z "$(ls -A "$WORK")" ] || { echo "SMOKE_WORK must be an empty folder: $WORK" >&2; exit 1; }
else
  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
fi

# Isolated git: no global or system config (hooks, signing, templates) of the machine.
export HOME="$WORK/home" GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
export GIT_AUTHOR_NAME="Smoke Test" GIT_AUTHOR_EMAIL="smoke@example.invalid"
export GIT_COMMITTER_NAME="Smoke Test" GIT_COMMITTER_EMAIL="smoke@example.invalid"
mkdir -p "$HOME"
git config --global init.defaultBranch main
git config --global advice.detachedHead false

# ---- stubs for uv and npm --------------------------------------------------------------------
STUBS="$WORK/stubs"
CALLS="$WORK/calls.log"
mkdir -p "$STUBS"
for tool in uv npm; do
  cat > "$STUBS/$tool" <<EOF
#!/usr/bin/env bash
if [ "\$*" = "--version" ]; then echo "$tool \${SMOKE_UV_VERSION:-0.13.7} (stub)"; exit 0; fi
echo "$tool \$* (in \$(basename "\$(pwd)"))" >> "$CALLS"
if [ -n "\${SMOKE_FAIL_TOOL:-}" ] && [ "\$SMOKE_FAIL_TOOL" = "$tool" ]; then echo "$tool failed (stub)" >&2; exit 1; fi
exit 0
EOF
  chmod +x "$STUBS/$tool"
done
export PATH="$STUBS:$PATH"

# ---- origin with two releases ----------------------------------------------------------------
SEED="$WORK/seed"
mkdir -p "$SEED/server" "$SEED/web"
cp "$SETUP" "$SEED/setup.sh"
chmod +x "$SEED/setup.sh"
echo '[project]' > "$SEED/server/pyproject.toml"
echo '{"name": "web"}' > "$SEED/web/package.json"
printf 'node_modules/\n' > "$SEED/.gitignore"
echo "1.0.0" > "$SEED/VERSION"
git -C "$SEED" init -q
git -C "$SEED" add -A
git -C "$SEED" commit -q -m "Release 1.0.0"
git -C "$SEED" tag -a v1.0.0 -m v1.0.0
echo "1.1.0" > "$SEED/VERSION"
printf '[tool.uv]\nrequired-version = ">=0.13"\n' > "$SEED/server/pyproject.toml"
git -C "$SEED" add -A
git -C "$SEED" commit -q -m "Release 1.1.0"
git -C "$SEED" tag v1.1.0   # a lightweight tag counts too
echo "1.2.0-dev" > "$SEED/VERSION"
git -C "$SEED" commit -q -am "Work after 1.1.0"
git -C "$SEED" tag v1.2.0-rc1   # not a release tag: must be ignored
git clone -q --bare "$SEED" "$WORK/origin.git"

CLONE="$WORK/clone"
git clone -q "$WORK/origin.git" "$CLONE"
git -C "$CLONE" checkout -q v1.0.0

# ---- helpers ---------------------------------------------------------------------------------
FAILS=0
OUT="$WORK/out.txt"

# run_update EXPECTED_CODE ARGS...  (stdin is not a terminal)
run_update() {
  local expected="$1"; shift
  local code=0
  : > "$CALLS"
  (cd "$CLONE" && ./setup.sh --update "$@") > "$OUT" 2>&1 < /dev/null || code=$?
  if [ "$code" != "$expected" ]; then
    echo "FAIL: setup.sh --update $* exited $code, expected $expected"
    sed 's/^/    | /' "$OUT"
    FAILS=$((FAILS + 1))
    return 1
  fi
  echo "ok:   setup.sh --update $* -> exit $code"
}

expect_line() {   # expect_line "exact line"
  if ! grep -Fxq -- "$1" "$OUT"; then
    echo "FAIL: missing line: $1"
    sed 's/^/    | /' "$OUT"
    FAILS=$((FAILS + 1))
  fi
}

expect_no_line() {
  if grep -Fxq -- "$1" "$OUT"; then
    echo "FAIL: unexpected line: $1"
    FAILS=$((FAILS + 1))
  fi
}

expect_version() {
  local got
  got="$(cat "$CLONE/VERSION")"
  if [ "$got" != "$1" ]; then
    echo "FAIL: VERSION is $got, expected $1"
    FAILS=$((FAILS + 1))
  fi
}

# ---- cases -----------------------------------------------------------------------------------
# Confirmation needed: no terminal and no --yes -> 2, nothing changes.
run_update 2 || true
expect_line "::error 2"
expect_no_line "::step checkout"
expect_version "1.0.0"

# Unknown tag -> 6, and an invalid tag name -> 2.
run_update 6 --tag v9.9.9 --yes || true
expect_line "::error 6"
expect_version "1.0.0"
run_update 2 --tag v1.2.0-rc1 --yes || true
run_update 2 --tag $'v1.1.0\nx' --yes || true   # one valid line is not enough

# Local change of a tracked file -> 3.
echo "changed" >> "$CLONE/VERSION"
run_update 3 --yes || true
expect_line "::error 3"
git -C "$CLONE" checkout -q -- VERSION
expect_version "1.0.0"

# uv is older than the new release needs -> 7 before anything is checked out.
export SMOKE_UV_VERSION=0.12.9
if run_update 7 --yes; then
  expect_no_line "::step checkout"
  grep -q "0.13.0 or later required (found 0.12.9)" "$OUT" || { echo "FAIL: the uv versions are not named"; FAILS=$((FAILS + 1)); }
fi
unset SMOKE_UV_VERSION
expect_version "1.0.0"

# A failing build step -> 7, with the way back printed.
export SMOKE_FAIL_TOOL=npm
if run_update 7 --yes; then
  expect_line "::step web"
  expect_line "::error 7"
  grep -q -- "--tag v1.0.0" "$OUT" || { echo "FAIL: no way back printed"; FAILS=$((FAILS + 1)); }
fi
unset SMOKE_FAIL_TOOL
git -C "$CLONE" checkout -q v1.0.0

# The update itself: v1.0.0 -> v1.1.0 (v1.2.0-rc1, the branch tip and a local branch named like the release are ignored).
git -C "$CLONE" branch -q v1.1.0 origin/main
if run_update 0 --yes; then
  for line in "::previous v1.0.0" "::step fetch" "::step checkout" "::step python" "::step web" "::done v1.1.0"; do
    expect_line "$line"
  done
  expect_version "1.1.0"
  grep -Fxq "uv sync --frozen (in server)" "$CALLS" || { echo "FAIL: uv sync --frozen not run in server/"; FAILS=$((FAILS + 1)); }
  grep -Fxq "npm ci --no-fund --no-audit --loglevel=error (in web)" "$CALLS" || { echo "FAIL: npm ci not run in web/"; FAILS=$((FAILS + 1)); }
  grep -Fxq "npm run build --silent (in web)" "$CALLS" || { echo "FAIL: npm run build not run in web/"; FAILS=$((FAILS + 1)); }
fi

# Again: already up to date -> 0, nothing runs.
if run_update 0 --yes; then
  expect_line "::uptodate v1.1.0"
  expect_no_line "::step checkout"
  [ ! -s "$CALLS" ] || { echo "FAIL: tools ran although up to date"; FAILS=$((FAILS + 1)); }
fi

# An explicit older tag (going back) works too.
if run_update 0 --tag v1.0.0 --yes; then
  expect_line "::done v1.0.0"
  expect_version "1.0.0"
fi

# Not exactly on a release tag (a development checkout) -> 4.
git -C "$CLONE" checkout -q main
run_update 4 --yes || true
expect_line "::error 4"
expect_version "1.2.0-dev"

# Not a git checkout at all -> 4.
ARCHIVE="$WORK/archive"
mkdir -p "$ARCHIVE"
cp "$CLONE/setup.sh" "$ARCHIVE/setup.sh"
code=0
(cd "$ARCHIVE" && ./setup.sh --update --yes) > "$OUT" 2>&1 < /dev/null || code=$?
if [ "$code" = 4 ] && grep -Fxq "::error 4" "$OUT"; then
  echo "ok:   setup.sh --update in a folder without git -> exit 4"
else
  echo "FAIL: setup.sh --update without git exited $code, expected 4"
  FAILS=$((FAILS + 1))
fi

# Usage errors -> 2.
code=0
(cd "$CLONE" && ./setup.sh --update --models none) > "$OUT" 2>&1 < /dev/null || code=$?
[ "$code" = 2 ] && echo "ok:   --update with --models -> exit 2" || { echo "FAIL: --update --models exited $code"; FAILS=$((FAILS + 1)); }
code=0
(cd "$CLONE" && ./setup.sh --tag v1.1.0) > "$OUT" 2>&1 < /dev/null || code=$?
[ "$code" = 2 ] && echo "ok:   --tag without --update -> exit 2" || { echo "FAIL: --tag alone exited $code"; FAILS=$((FAILS + 1)); }

# ---- install.sh: a branch named like the release never wins, not in a new copy and not in an update ----
RELEASES="$WORK/releases"
mkdir -p "$RELEASES"
git -C "$RELEASES" init -q
printf '#!/bin/sh\nexit 0\n' > "$RELEASES/setup.sh"
chmod +x "$RELEASES/setup.sh"
for version in 1.0.0 1.1.0; do
  echo "$version" > "$RELEASES/VERSION"
  git -C "$RELEASES" add -A
  git -C "$RELEASES" commit -q -m "Release $version"
  git -C "$RELEASES" tag "v$version"
done
echo "from a branch" > "$RELEASES/VERSION"
git -C "$RELEASES" commit -q -am "Not a release"
git -C "$RELEASES" branch v1.0.0
git -C "$RELEASES" branch v1.1.0

expect_install() {   # expect_install REF EXPECTED_CODE VERSION
  local got code=0
  STUDIO_HOME="$WORK/installed" CLOUDFREE_REPO_URL="file://$RELEASES" CLOUDFREE_REF="$1" \
    sh "$SOURCE_REPO/install.sh" > "$OUT" 2>&1 < /dev/null || code=$?
  got="$(cat "$WORK/installed/website/VERSION" 2>/dev/null || echo nothing)"
  if [ "$code" = "$2" ] && [ "$got" = "$3" ]; then
    echo "ok:   install.sh $1 -> $3"
  else
    echo "FAIL: install.sh $1 exited $code and installed: $got, expected $2 and $3"
    sed 's/^/    | /' "$OUT"
    FAILS=$((FAILS + 1))
  fi
}
expect_install v9.9.9 1 nothing
expect_install v1.0.0 0 1.0.0
git -C "$WORK/installed/website" branch -q v1.1.0 origin/main
expect_install v1.1.0 0 1.1.0

if [ "$FAILS" -gt 0 ]; then
  echo "setup --update smoke test: $FAILS failure(s)"
  exit 1
fi
echo "setup --update smoke test ok"
