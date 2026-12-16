#!/usr/bin/env bash
# Git-Hook für Cloudfree Studio einrichten (einmalig, nur in diesem Klon):
#
#   scripts/install-hooks.sh             # pre-commit-Hook anlegen
#   scripts/install-hooks.sh --entfernen # wieder entfernen (in den Papierkorb)
#
# Der Hook ist nur ein kleiner Verweis auf scripts/pre-commit.sh. Änderungen an
# der Prüfung wirken deshalb sofort, ohne neu zu installieren. Ein fremder
# pre-commit-Hook wird nie überschrieben.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
HOOK="$(git rev-parse --git-path hooks/pre-commit)"
case "$HOOK" in /*) ;; *) HOOK="$REPO/$HOOK" ;; esac
MARKE="# studio-pre-commit-hook"

ist_unserer() { [ -f "$HOOK" ] && grep -qF "$MARKE" "$HOOK"; }

if [ "${1:-}" = "--entfernen" ]; then
  if ist_unserer; then
    ZIEL="$HOME/.Trash/studio-pre-commit-$(date +%Y%m%d-%H%M%S)"
    mv "$HOOK" "$ZIEL"
    echo "Hook entfernt (liegt im Papierkorb: $ZIEL)."
  else
    echo "Kein Cloudfree-Studio-Hook installiert, nichts zu tun."
  fi
  exit 0
fi
if [ -n "${1:-}" ]; then
  echo "Unbekannte Option: $1 (erlaubt: --entfernen)" >&2
  exit 2
fi

if [ -e "$HOOK" ] && ! ist_unserer; then
  echo "Es gibt schon einen eigenen pre-commit-Hook: $HOOK" >&2
  echo "Er bleibt unverändert. Bitte selbst zusammenführen oder vorher wegräumen." >&2
  exit 1
fi

mkdir -p "$(dirname "$HOOK")"
cat > "$HOOK" <<EOF
#!/usr/bin/env bash
$MARKE
# Angelegt von scripts/install-hooks.sh. Entfernen: scripts/install-hooks.sh --entfernen
exec "\$(git rev-parse --show-toplevel)/scripts/pre-commit.sh" "\$@"
EOF
chmod +x "$HOOK" scripts/pre-commit.sh
echo "pre-commit-Hook eingerichtet: $HOOK"
echo "Er prüft vor jedem Commit: ruff + pytest (server/), tsc + ESLint + Vitest (web/)."

if [ ! -d web/tools/eslint/node_modules ]; then
  echo "Hinweis: ESLint ist noch nicht eingerichtet. Einmal ausführen: cd web && npm run lint:setup"
fi
