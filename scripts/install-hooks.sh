#!/usr/bin/env bash
# Set up the git hook for Cloudfree Studio (once, in this clone only):
#
#   scripts/install-hooks.sh           # install the pre-commit hook
#   scripts/install-hooks.sh --remove  # remove it again (moved to the Trash)
#
# The hook is only a small pointer to scripts/pre-commit.sh, so changes to the
# checks take effect immediately without reinstalling. A pre-commit hook that is
# not ours is never overwritten.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
HOOK="$(git rev-parse --git-path hooks/pre-commit)"
case "$HOOK" in /*) ;; *) HOOK="$REPO/$HOOK" ;; esac
MARKER="# studio-pre-commit-hook"

is_ours() { [ -f "$HOOK" ] && grep -qF "$MARKER" "$HOOK"; }

if [ "${1:-}" = "--remove" ] || [ "${1:-}" = "--entfernen" ]; then
  if is_ours; then
    TARGET="$HOME/.Trash/studio-pre-commit-$(date +%Y%m%d-%H%M%S)"
    mv "$HOOK" "$TARGET"
    echo "Hook removed (moved to the Trash: $TARGET)."
  else
    echo "No Cloudfree Studio hook installed, nothing to do."
  fi
  exit 0
fi
if [ -n "${1:-}" ]; then
  echo "Unknown option: $1 (allowed: --remove)" >&2
  exit 2
fi

if [ -e "$HOOK" ] && ! is_ours; then
  echo "There is already another pre-commit hook: $HOOK" >&2
  echo "It stays unchanged. Merge it yourself or move it away first." >&2
  exit 1
fi

mkdir -p "$(dirname "$HOOK")"
cat > "$HOOK" <<EOF
#!/usr/bin/env bash
$MARKER
# Created by scripts/install-hooks.sh. Remove with: scripts/install-hooks.sh --remove
exec "\$(git rev-parse --show-toplevel)/scripts/pre-commit.sh" "\$@"
EOF
chmod +x "$HOOK" scripts/pre-commit.sh
echo "pre-commit hook installed: $HOOK"
echo "Before every commit it runs: ruff + pytest (server/), tsc + ESLint + Vitest (web/)."

if [ ! -d web/tools/eslint/node_modules ]; then
  echo "Note: ESLint is not set up yet. Run once: cd web && npm run lint:setup"
fi
