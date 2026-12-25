#!/usr/bin/env bash
# Smoke test of the built Linux desktop app (GitHub Actions only, needs Xvfb and a D-Bus session).
# Starts the app with a fake repo whose start.sh runs tests/fake_studio.py and checks that the app
# found the repo, started the "server" with the expected environment and logged to app.log.
# Then the contract with the mode supervisor (scripts/studio_modes.py): a window in Offline with its session key, a
# change of the mode, the orders on stdin, the end of the pipe, the dialogs. The lock itself is not part of this test
# (scripts/ci/modes_linux_check.py proves it), so the app is started here in place of the supervisor.
# Usage: smoke_linux.sh <path to the built cloudfree-studio binary>
set -euo pipefail

BIN="$1"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
REPO="$WORK/repo"
HOME_DIR="$WORK/home"
PORT=8877

mkdir -p "$REPO/server" "$HOME_DIR"
touch "$REPO/server/pyproject.toml"
cp "$HERE/fake_studio.py" "$REPO/fake_studio.py"
cat > "$REPO/start.sh" <<'EOF'
#!/usr/bin/env bash
sleep "${FAKE_DELAY:-0}"
exec python3 "$(dirname "$0")/fake_studio.py"
EOF

# In Offline and Enterprise a server that lies next to the app wins over CLOUDFREE_REPO, and target/release has one.
mkdir "$WORK/app"
cp "$BIN" "$WORK/app/cloudfree-studio"
BIN="$WORK/app/cloudfree-studio"

export STUDIO_HOME="$HOME_DIR" CLOUDFREE_REPO="$REPO" STUDIO_PORT="$PORT" CLOUDFREE_LANG=en

# The delay leaves the start page time to load before the page of Studio takes its place.
FAKE_DELAY=8 dbus-run-session -- xvfb-run -a "$BIN" > "$WORK/app-output.log" 2>&1 &
APP=$!

cleanup() {
  kill "$APP" 2>/dev/null || true
  pkill -f "$REPO/fake_studio.py" 2>/dev/null || true
  # Anchored: this script's own command line contains "$BIN" too, an unanchored match would end it
  pkill -f "^$BIN( |$)" 2>/dev/null || true
}
trap cleanup EXIT

ok=0
for _ in $(seq 1 90); do
  if curl -sf "http://127.0.0.1:$PORT/api/status" >/dev/null; then ok=1; break; fi
  sleep 1
done

LOG="$HOME_DIR/data/logs/app.log"
echo "== app output"; cat "$WORK/app-output.log" || true
echo "== app.log"; cat "$LOG" || true
if [ "$ok" != 1 ]; then echo "::error::the app did not start the fake server"; exit 1; fi

sleep 3
grep -q "Starting Cloudfree Studio" "$LOG"
grep -q "The start page is open." "$LOG" || { echo "::error::the start page may not call its commands (capabilities)"; exit 1; }
python3 - "$HOME_DIR/fake-env.json" "$HOME_DIR" <<'EOF'
import json, sys
env = json.load(open(sys.argv[1], encoding="utf-8"))
print(env)
assert env["token_len"] == 64 and env["token_hex"], "STUDIO_SHUTDOWN_TOKEN missing or malformed"
assert env["cloudfree_app"] == "desktop", env["cloudfree_app"]
assert env["pythonutf8"] == "1"
assert env["home"] == sys.argv[2], env["home"]
assert not env["appdir_leaked"]
EOF
# The language of the fake Studio (de) must have reached the app's state file.
STATE="$(find "$HOME/.config" -path '*local.cloudfree.studio*' -name state.json 2>/dev/null | head -n 1)"
if [ -n "$STATE" ]; then echo "== state.json"; cat "$STATE"; grep -q '"language": "de"' "$STATE"; fi
echo "== Standard ok"
cleanup
sleep 2

# ---- Offline, as the supervisor starts it -------------------------------------------------------
unset STUDIO_PORT
export BIN WORK REPO
dbus-run-session -- xvfb-run -a bash "$HERE/smoke_modes.sh"
echo "desktop smoke test ok"
