#!/usr/bin/env bash
# Lokale Prüfung vor jedem Commit (dieselben Prüfungen laufen in .github/workflows/ci.yml). Wird vom Git-Hook aufgerufen,
# den scripts/install-hooks.sh einrichtet, und lässt sich auch direkt starten:
#
#   scripts/pre-commit.sh          # prüft, was die vorgemerkten Dateien betrifft
#   scripts/pre-commit.sh --alles  # prüft Server und Web, egal was vorgemerkt ist
#
# Server (server/): ruff check, pytest -q
# Web (web/):       tsc, ESLint, Vitest
#
# Geprüft wird der Arbeitsstand auf der Platte, nicht nur das Vorgemerkte.
# Die Tests nutzen Wegwerf-Ordner und Fakes: kein Modell, keine Engine, kein Port 8790.
# Im Notfall ohne Prüfung committen: git commit --no-verify
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

ALLES=0
for arg in "$@"; do
  case "$arg" in
    --alles) ALLES=1 ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unbekannte Option: $arg" >&2; exit 2 ;;
  esac
done

SERVER=0
WEB=0
if [ "$ALLES" = "1" ] || ! git rev-parse --verify -q HEAD >/dev/null; then
  SERVER=1
  WEB=1
else
  while IFS= read -r f; do
    case "$f" in
      server/*) SERVER=1 ;;
      web/*) WEB=1 ;;
      scripts/pre-commit.sh) SERVER=1; WEB=1 ;;
    esac
  done < <(git diff --cached --name-only --diff-filter=ACMRD)
fi

if [ "$SERVER" = "0" ] && [ "$WEB" = "0" ]; then
  echo "pre-commit: keine Änderungen an server/ oder web/, nichts zu prüfen."
  exit 0
fi

FEHLER=()
schritt() {
  # schritt "<Name>" <Befehl …>: Befehl ausführen, Ausgabe nur bei Fehler zeigen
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
    printf 'FEHLER\n'
    printf '%s\n' "$out" | tail -n 40 | sed 's/^/    /'
    FEHLER+=("$name")
  fi
}

echo "pre-commit: Cloudfree Studio prüfen …"

if [ "$SERVER" = "1" ]; then
  if ! command -v uv >/dev/null 2>&1; then
    echo "  'uv' fehlt (brew install uv)." >&2
    exit 1
  fi
  schritt "Server: ruff" bash -c 'cd server && uv run --quiet ruff check .'
  schritt "Server: pytest" bash -c 'cd server && uv run --quiet pytest -q -p no:cacheprovider'
fi

if [ "$WEB" = "1" ]; then
  if [ ! -d web/node_modules ]; then
    echo "  web/node_modules fehlt: einmal 'cd web && npm install' ausführen." >&2
    exit 1
  fi
  schritt "Web: tsc" bash -c 'cd web && npx --no-install tsc -b --noEmit'
  if [ -d web/tools/eslint/node_modules ]; then
    schritt "Web: ESLint" bash -c 'cd web && npm run --silent lint'
  else
    echo "  Web: ESLint            fehlt: einmal 'cd web && npm run lint:setup' ausführen." >&2
    FEHLER+=("Web: ESLint (nicht eingerichtet)")
  fi
  schritt "Web: Vitest" bash -c 'cd web && npx --no-install vitest run --reporter=dot'
fi

if [ ${#FEHLER[@]} -gt 0 ]; then
  echo
  echo "pre-commit: Commit angehalten. Fehlgeschlagen: ${FEHLER[*]}"
  echo "Beheben und erneut committen (im Notfall: git commit --no-verify)."
  exit 1
fi
echo "pre-commit: alles grün."
