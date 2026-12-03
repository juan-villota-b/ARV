#!/usr/bin/env bash
# End-to-end acceptance test: start the full stack, drive it with Spanish
# orders, verify every result, measure STOP latency and clean up.
#
#   scripts/arv_e2e.sh [house]
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

HOUSE="${1:-msd-040a1411-piso-compacto}"
LOG="$ARV_ROOT/docs/evidence/e2e_${HOUSE}.log"
: > "$LOG"
FAIL=0

pass() { printf '[e2e] PASS %s\n' "$1" | tee -a "$LOG"; }
fail() { printf '[e2e] FAIL %s: %s\n' "$1" "$2" | tee -a "$LOG"; FAIL=1; }

expect() {
  local label="$1" pattern="$2"
  shift 2
  local tmp
  tmp="$(mktemp)"
  timeout -k 2 260 bash "$SCRIPT_DIR/arv_console.sh" "$@" >"$tmp" 2>&1
  echo "=== $label" >>"$LOG"
  cat "$tmp" >>"$LOG"
  if grep -qE "$pattern" "$tmp"; then
    pass "$label"
  else
    fail "$label" "pattern '$pattern' not found"
  fi
  rm -f "$tmp"
}

cleanup() {
  "$SCRIPT_DIR/arv_demo.sh" stop >>"$LOG" 2>&1 || true
}
trap cleanup EXIT

echo "=== start $HOUSE" >>"$LOG"
if ! "$SCRIPT_DIR/arv_demo.sh" start "$HOUSE" >>"$LOG" 2>&1; then
  fail "start" "demo did not start"
  exit 1
fi
# AMCL/map are latched on startup; give localization a few updates.
sleep 15

expect "STATUS" "STATUS: ok" --once "¿dónde estás?" --wait 4
expect "GOTO sala" "GOTO: ok" --once "ve a la sala" --wait 110
expect "GOTO baño" "GOTO: ok" --once "ve al baño" --wait 180
expect "ROTATE" "ROTATE: ok" --once "girá noventa grados a la izquierda" --wait 15

# STOP has to be measured while Nav2 is driving, not while idle.
# Drive toward a room so STOP is measured while a goal is active. This step is
# best effort: the assertion is the STOP latency below, not this goal.
timeout -k 2 15 bash "$SCRIPT_DIR/arv_console.sh" --once "ve al dormitorio 2" --wait 3 \
  >/dev/null 2>&1 || true
sleep 6
expect "STOP" "stopped" --once "pará" --wait 4
LATENCY="$(grep -E "STOP: zero velocity" "$ARV_RUN_DIR/arv.log" | tail -1 | sed -E 's/.*in ([0-9.]+) ms.*/\1/')"
if [ -n "${LATENCY:-}" ] && awk -v value="$LATENCY" 'BEGIN { exit !(value < 100) }'; then
  pass "STOP latency ${LATENCY} ms"
else
  fail "STOP latency" "measured '${LATENCY:-missing}' ms"
fi

expect "reject manipulation" "rejected" --once "abrí la puerta" --wait 6

cleanup
trap - EXIT
cp "$ARV_RUN_DIR/arv.log" "$LOG.node.log" 2>/dev/null || true

GZ_COUNT="$(ps -eo cmd | grep -c '[g]z-sim' || true)"
if [ "$GZ_COUNT" -eq 0 ]; then
  pass "cleanup (gz processes = 0)"
else
  fail "cleanup" "$GZ_COUNT gz processes remain"
fi

if [ "$FAIL" -eq 0 ]; then
  printf '[e2e] RESULT: PASS\n' | tee -a "$LOG"
else
  printf '[e2e] RESULT: FAIL\n' | tee -a "$LOG"
fi
exit "$FAIL"
