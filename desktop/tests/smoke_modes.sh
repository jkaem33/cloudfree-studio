#!/usr/bin/env bash
# The second part of smoke_linux.sh, inside its display and D-Bus session. Needs BIN, WORK and REPO.
set -euo pipefail

export CLOUDFREE_REPO="$REPO" CLOUDFREE_LANG=en STUDIO_UNIFIED=1 STUDIO_MODE=offline STUDIO_PINNED=0
APP=""

fail() {
  echo "::error::$1"
  echo "== stdout"; cat "$WORK/said" 2>/dev/null || true
  echo "== stderr"; tail -n 40 "$WORK/stderr" 2>/dev/null || true
  echo "== app.log"; cat "$STUDIO_HOME/data/logs/app.log" 2>/dev/null || true
  [ -z "$APP" ] || kill "$APP" 2>/dev/null || true
  exit 1
}

# start <name> <port>: the app with pipes, like the supervisor. Descriptor 3 is our end of its stdin.
start() {
  export STUDIO_HOME="$WORK/$1" STUDIO_PORT="$2"
  mkdir -p "$STUDIO_HOME/tmp"
  rm -f "$WORK/orders" "$WORK/said"
  mkfifo "$WORK/orders"
  exec 3<>"$WORK/orders"
  "$BIN" <"$WORK/orders" >"$WORK/said" 2>"$WORK/stderr" 3>&- &
  APP=$!
}

# ends <seconds> <exit code> <last word on stdout>
ends() {
  local code=0
  for _ in $(seq 1 "$1"); do
    kill -0 "$APP" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$APP" 2>/dev/null; then fail "the app still runs after $1 s"; fi
  wait "$APP" || code=$?
  APP=""
  exec 3>&-
  [ "$code" = "$2" ] || fail "exit code $code instead of $2"
  [ "$(cat "$WORK/said")" = "$3" ] || fail "stdout is not '$3'"
  if pgrep -f "$REPO/fake_studio.py" >/dev/null; then fail "the server still runs"; fi
}

# The page came with the cookie, so Offline is open.
opened() {
  for _ in $(seq 1 60); do
    grep -q '"page_with_cookie": true' "$STUDIO_HOME/fake-session.json" 2>/dev/null && return 0
    sleep 1
  done
  fail "the page was not opened with the session cookie"
}

echo "== a change of the mode that the page asks for"
export FAKE_ACTION=enterprise
start change 8861
opened
ends 40 0 "switch:enterprise"
python3 - "$STUDIO_HOME" <<'EOF'
import json, pathlib, sys
home = pathlib.Path(sys.argv[1])
env = json.loads((home / "fake-env.json").read_text(encoding="utf-8"))
seen = json.loads((home / "fake-session.json").read_text(encoding="utf-8"))
print(env, seen)
assert env["key_len"] == 64 and env["token_len"] == 64
assert env["mode"] == "offline" and env["port"] == 8861
assert seen["app_with_header"] and seen["page_with_cookie"]
assert seen["host"] == "127.0.0.1:8861"
assert not seen["refused"], "a request came without the key"
EOF
unset FAKE_ACTION

echo "== a second start brings the window to the front, then the supervisor locks"
start lock 8862
opened
timeout 25 env -u STUDIO_UNIFIED -u STUDIO_MODE CLOUDFREE_FOCUS=1 "$BIN" 3>&- || fail "CLOUDFREE_FOCUS=1 ended with $?"
echo lock >&3
ends 19 0 "switch:lock"

echo "== the supervisor is gone"
start orphan 8863
opened
exec 3>&-
ends 19 0 ""

# The fake page has no countdown, so this is the lock of the app itself: 1 minute and 30 s, looked at every 5 s.
export STUDIO_MODE=enterprise STUDIO_POLICY='{"idle_minutes": 1}'
for server in runs ended; do
  echo "== Enterprise, nobody there, the server $server"
  start "idle-$server" 8864
  opened
  began=$SECONDS
  if [ "$server" = ended ]; then pkill -f "$REPO/fake_studio.py"; fi
  ends 110 0 "switch:lock"
  took=$((SECONDS - began))
  echo "locked after $took s"
  [ "$took" -ge 60 ] || fail "locked too early"
done
export STUDIO_MODE=offline
unset STUDIO_POLICY

echo "== an unknown mode opens nothing"
code=0
STUDIO_MODE=strict timeout 5 "$BIN" </dev/null >"$WORK/said" 2>/dev/null 3>&- || code=$?
[ "$code" != 0 ] || fail "an unknown mode ended without an error"
[ ! -s "$WORK/said" ] || fail "an unknown mode wrote to stdout"
if pgrep -f "$REPO/fake_studio.py" >/dev/null; then fail "an unknown mode started a server"; fi

echo "== dialogs"
unset STUDIO_UNIFIED STUDIO_MODE STUDIO_PINNED
# dialog <exit code> <stdout> <arguments …>
dialog() {
  local want="$1" text="$2" code=0
  shift 2
  timeout 30 "$BIN" "$@" </dev/null >"$WORK/said" 2>"$WORK/stderr" || code=$?
  [ "$code" = "$want" ] || fail "$*: exit code $code instead of $want"
  [ "$(cat "$WORK/said")" = "$text" ] || fail "$*: stdout is not '$text'"
}
dialog 3 "" --studio-auth
dialog 1 "" --studio-dialog nonsense
dialog 0 "force" --studio-dialog volume 3   # nobody answers: it closes by force after the time

echo "== the modes ok"
