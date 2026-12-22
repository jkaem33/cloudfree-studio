#!/usr/bin/env bash
# Builds Cloudfree.app (the Mac shell for Cloudfree Studio) from Sources/ – no Xcode project needed.
#   ./mac-app/build.sh            builds into mac-app/build/Cloudfree.app
#   ./mac-app/build.sh --install  builds and puts the app into /Applications (the old one goes to the Trash)
#   ./mac-app/build.sh --release  builds without this machine's repo path (for the release zip; used by CI)
set -euo pipefail

cd "$(dirname "$0")"
HERE="$(pwd)"
REPO="$(cd .. && pwd)"
OUT="$HERE/build/Cloudfree.app"
BUILD="$(date +%Y%m%d%H%M)"

command -v swiftc >/dev/null || { echo "Error: swiftc is missing (install Xcode or the Command Line Tools: xcode-select --install)." >&2; exit 1; }

rm -rf "$HERE/build"
mkdir -p "$OUT/Contents/MacOS" "$OUT/Contents/Resources"

echo "Compiling …"
swiftc -O -swift-version 6 \
  -target "$(uname -m)-apple-macos14.0" \
  -framework AppKit -framework WebKit -framework UserNotifications \
  Sources/*.swift -o "$OUT/Contents/MacOS/Cloudfree"

if [ "${1:-}" = "--release" ]; then
  # Release build: no path of this machine in the bundle; the app then uses ~/Projekte/studio/website.
  sed -e "/CloudfreeRepoPath/d" -e "s|@BUILD@|$BUILD|" Info.plist.in > "$OUT/Contents/Info.plist"
else
  sed -e "s|@REPO@|$REPO|" -e "s|@BUILD@|$BUILD|" Info.plist.in > "$OUT/Contents/Info.plist"
fi
plutil -lint "$OUT/Contents/Info.plist" >/dev/null
cp Resources/AppIcon.icns Resources/CloudfreeMenuTemplate*.png "$OUT/Contents/Resources/"
# InfoPlist.strings per language (microphone prompt, copyright); macOS picks one by its own language
cp -R Resources/en.lproj Resources/de.lproj "$OUT/Contents/Resources/"

if [ "${1:-}" = "--release" ] && [ -n "${STUDIO_PORTABLE_RUNTIME:-}" ]; then
  test -x "$STUDIO_PORTABLE_RUNTIME/start.sh"
  ditto "$STUDIO_PORTABLE_RUNTIME" "$OUT/Contents/Resources/Studio"
  # The bundled libraries decide which macOS the app needs (scripts/portable.py)
  if [ -f "$STUDIO_PORTABLE_RUNTIME/macos.txt" ]; then
    plutil -replace LSMinimumSystemVersion -string "$(cat "$STUDIO_PORTABLE_RUNTIME/macos.txt")" "$OUT/Contents/Info.plist"
  fi
fi

if [ "${STUDIO_MODES_BUILD:-1}" = "1" ] && [ "${STUDIO_ENTERPRISE_BUILD:-}" != "1" ] && [ "${1:-}" = "--release" ] && [ -n "${STUDIO_PORTABLE_RUNTIME:-}" ]; then
  test "${1:-}" = "--release"
  base="$OUT/Contents/Resources/Studio"
  test -x "$base/runtime/bin/python3.13"
  cp "$REPO/scripts/"{enterprise_launcher,model_worker,studio_modes}.py "$base/"
  touch "$base/runtime/lib/python3.13/site-packages/studio_server/modes.lock"
  plutil -insert StudioModes -bool YES "$OUT/Contents/Info.plist"
elif [ "${STUDIO_ENTERPRISE_BUILD:-}" = "1" ]; then
  test "${1:-}" = "--release"
  base="$OUT/Contents/Resources/Studio"
  test -x "$base/runtime/bin/python3.13"
  cp "$REPO/scripts/enterprise_launcher.py" "$base/"
  touch "$base/runtime/lib/python3.13/site-packages/studio_server/enterprise.lock"
  plutil -insert StudioEnterprise -bool YES "$OUT/Contents/Info.plist"
  plutil -replace CFBundleIdentifier -string local.cloudfree.studio.enterprise "$OUT/Contents/Info.plist"
  cp "$REPO/scripts/Enterprise.command" "$HERE/build/"
fi

# Ad-hoc signed: runs on this Mac without a warning, but is not meant for redistribution.
codesign --force --sign - --timestamp=none "$OUT"
codesign --verify --strict "$OUT"
echo "Built: $OUT"

if [ "${1:-}" = "--install" ]; then
  if pgrep -xq Cloudfree; then
    echo "Error: Cloudfree is still running. Quit it first (⌘Q), then install again." >&2
    exit 1
  fi
  if [ -e /Applications/Cloudfree.app ]; then
    TRASH="$HOME/.Trash/Cloudfree-old-$BUILD.app"
    mv /Applications/Cloudfree.app "$TRASH"
    echo "Old version moved to the Trash: $TRASH"
  fi
  ditto "$OUT" /Applications/Cloudfree.app
  # refresh the Finder and Dock icon cache
  touch /Applications/Cloudfree.app
  echo "Installed: /Applications/Cloudfree.app"
fi
