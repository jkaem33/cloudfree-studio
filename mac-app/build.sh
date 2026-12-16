#!/usr/bin/env bash
# Baut Cloudfree.app (Mac-Hülle für Cloudfree Studio) aus Sources/ – ohne Xcode-Projekt.
#   ./mac-app/build.sh            baut nach mac-app/build/Cloudfree.app
#   ./mac-app/build.sh --install  baut und legt die App nach /Applications (die alte in den Papierkorb)
set -euo pipefail

cd "$(dirname "$0")"
HERE="$(pwd)"
REPO="$(cd .. && pwd)"
OUT="$HERE/build/Cloudfree.app"
BUILD="$(date +%Y%m%d%H%M)"

command -v swiftc >/dev/null || { echo "Fehler: swiftc fehlt (Xcode oder Command Line Tools installieren)." >&2; exit 1; }

rm -rf "$HERE/build"
mkdir -p "$OUT/Contents/MacOS" "$OUT/Contents/Resources"

echo "Kompiliere …"
swiftc -O -swift-version 6 \
  -target "$(uname -m)-apple-macos14.0" \
  -framework AppKit -framework WebKit -framework UserNotifications \
  Sources/*.swift -o "$OUT/Contents/MacOS/Cloudfree"

sed -e "s|@REPO@|$REPO|" -e "s|@BUILD@|$BUILD|" Info.plist.in > "$OUT/Contents/Info.plist"
plutil -lint "$OUT/Contents/Info.plist" >/dev/null
cp Resources/AppIcon.icns Resources/CloudfreeMenuTemplate*.png "$OUT/Contents/Resources/"

# Ad-hoc signiert: läuft auf diesem Mac ohne Warnung, ist aber nicht zum Weitergeben gedacht.
codesign --force --sign - --timestamp=none "$OUT"
codesign --verify --strict "$OUT"
echo "Gebaut: $OUT"

if [ "${1:-}" = "--install" ]; then
  if pgrep -xq Cloudfree; then
    echo "Fehler: Cloudfree läuft noch. Erst beenden (⌘Q), dann erneut installieren." >&2
    exit 1
  fi
  if [ -e /Applications/Cloudfree.app ]; then
    TRASH="$HOME/.Trash/Cloudfree-alt-$BUILD.app"
    mv /Applications/Cloudfree.app "$TRASH"
    echo "Alte Version liegt im Papierkorb: $TRASH"
  fi
  ditto "$OUT" /Applications/Cloudfree.app
  # Icon-Cache von Finder und Dock auffrischen
  touch /Applications/Cloudfree.app
  echo "Installiert: /Applications/Cloudfree.app"
fi
