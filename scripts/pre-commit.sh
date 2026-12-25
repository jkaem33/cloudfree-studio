#!/usr/bin/env bash
# Local checks before every commit (the same checks run in .github/workflows/ci.yml). Called by the
# git hook that scripts/install-hooks.sh sets up; can also be run directly:
#
#   scripts/pre-commit.sh        # checks what the staged files touch
#   scripts/pre-commit.sh --all  # checks server and web, whatever is staged
#
# Server (server/, scripts/*.py): ruff check, pytest -q
# Web (web/):       tsc, ESLint, Vitest
#
# Checks the working tree on disk, not just what is staged.
# The tests use throwaway folders and fakes: no model, no engine, no port 8790.
# In an emergency, commit without checks: git commit --no-verify
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

ALL=0
for arg in "$@"; do
  case "$arg" in
    --all|--alles) ALL=1 ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

SERVER=0
WEB=0
if [ "$ALL" = "1" ] || ! git rev-parse --verify -q HEAD >/dev/null; then
  SERVER=1
  WEB=1
else
  while IFS= read -r f; do
    case "$f" in
      server/*|scripts/*.py|docs/LICENSES.md|docs/MODES.md) SERVER=1 ;;
      web/*) WEB=1 ;;
      scripts/pre-commit.sh) SERVER=1; WEB=1 ;;
    esac
  done < <(git diff --cached --name-only --diff-filter=ACMRD)
fi

if [ "$SERVER" = "0" ] && [ "$WEB" = "0" ]; then
  echo "pre-commit: no changes in server/ or web/, nothing to check."
  exit 0
fi

# In a hook, git names its repository in variables (GIT_DIR, GIT_INDEX_FILE). Tests that run git in a throwaway
# folder would change this repository instead.
unset $(git rev-parse --local-env-vars)

FAILED=()
step() {
  # step "<name>" <command …>: run the command, show its output only on failure
  local name="$1"
  shift
  local start out rc
  start=$(date +%s)
  printf '  %-22s' "$name"
  out="$("$@" 2>&1)"
  rc=$?
  if [ $rc -eq 0 ]; then
    printf 'ok (%ss)\n' "$(( $(date +%s) - start ))"
  else
    printf 'FAILED\n'
    printf '%s\n' "$out" | tail -n 40 | sed 's/^/    /'
    FAILED+=("$name")
  fi
}

echo "pre-commit: checking Cloudfree Studio …"

if [ "$SERVER" = "1" ]; then
  if ! command -v uv >/dev/null 2>&1; then
    echo "  'uv' missing (brew install uv)." >&2
    exit 1
  fi
  step "Server: ruff" bash -c 'cd server && uv run --quiet ruff check . ../scripts'
  step "Server: pytest" bash -c 'cd server && uv run --quiet pytest -q -p no:cacheprovider'
fi

if [ "$WEB" = "1" ]; then
  if [ ! -d web/node_modules ]; then
    echo "  web/node_modules missing: run 'cd web && npm install' once." >&2
    exit 1
  fi
  step "Web: tsc" bash -c 'cd web && npx --no-install tsc -b --noEmit'
  if [ -d web/tools/eslint/node_modules ]; then
    step "Web: ESLint" bash -c 'cd web && npm run --silent lint'
  else
    echo "  Web: ESLint            missing: run 'cd web && npm run lint:setup' once." >&2
    FAILED+=("Web: ESLint (not set up)")
  fi
  step "Web: Vitest" bash -c 'cd web && npx --no-install vitest run --reporter=dot'
fi

if [ ${#FAILED[@]} -gt 0 ]; then
  echo
  echo "pre-commit: commit stopped. Failed: ${FAILED[*]}"
  echo "Fix and commit again (in an emergency: git commit --no-verify)."
  exit 1
fi
echo "pre-commit: all green."
