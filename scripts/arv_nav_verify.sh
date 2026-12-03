#!/usr/bin/env bash
# Headless navigation + control acceptance test for ARV.
#
#   scripts/arv_nav_verify.sh [house]
#
# Starts an isolated stack (its own ROS_DOMAIN_ID and GZ_PARTITION), drives the
# robot with CORTEX orders and checks:
#   * map-aware A* navigation from the live pose to a named place (both ways),
#   * a two-command sequence in one sentence ("ve a la sala y luego al baño"),
#   * real-time replanning around a LiDAR-detected obstacle absent from the map,
#   * STOP latency and no contact-level LiDAR clearance,
#   * Gazebo ground-truth pose vs odometry (wheel slip / collisions).
#
# It never calls arv_kill.sh: only the process groups it started are stopped,
# so it can run next to another ARV session.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

HOUSE="${1:-msd-040a1411-piso-compacto}"
export ROS_DOMAIN_ID="${ARV_VERIFY_DOMAIN:-42}"
export GZ_PARTITION="${ARV_VERIFY_PARTITION:-arv-nav-verify}"
export ARV_RUN_DIR="${ARV_VERIFY_RUN_DIR:-/tmp/opencode/arv-nav-run}"
mkdir -p "$ARV_RUN_DIR"
rm -f "$ARV_RUN_DIR"/*.pid
LOG="$ARV_ROOT/docs/evidence/nav_verify_${HOUSE}.log"
RESULTS="$ARV_RUN_DIR/nav_verify.results"
: >"$LOG"
: >"$RESULTS"
FAIL=0
SITE="$ARV_ROOT/sites/site_${HOUSE}.yaml"

pass() { printf '[verify] PASS %s\n' "$1" | tee -a "$LOG" "$RESULTS"; }
fail() { printf '[verify] FAIL %s: %s\n' "$1" "$2" | tee -a "$LOG" "$RESULTS"; FAIL=1; }

start_bg() {
  local name="$1"
  shift
  setsid "$@" >>"$LOG" 2>&1 &
  local pid=$!
  printf '%s\n' "$pid" >"$ARV_RUN_DIR/$name.pid"
}

kill_tree() {
  local pid="$1" signal="$2" child
  for child in $(pgrep -P "$pid" 2>/dev/null); do
    kill_tree "$child" "$signal"
  done
  kill -"$signal" "$pid" 2>/dev/null || true
}

stop_own() {
  local file pid
  for file in "$ARV_RUN_DIR"/*.pid; do
    [ -e "$file" ] || continue
    pid="$(cat "$file" 2>/dev/null || true)"
    [ -n "$pid" ] && kill_tree "$pid" INT
  done
  sleep 3
  for file in "$ARV_RUN_DIR"/*.pid; do
    [ -e "$file" ] || continue
    pid="$(cat "$file" 2>/dev/null || true)"
    [ -n "$pid" ] && kill_tree "$pid" KILL
    rm -f "$file"
  done
}
trap stop_own EXIT

wait_topic() {
  local topic="$1" timeout="${2:-60}" started
  started=$(date +%s)
  while true; do
    if ros2 topic list 2>/dev/null | grep -qx "$topic"; then return 0; fi
    [ $(( $(date +%s) - started )) -ge "$timeout" ] && return 1
    sleep 0.5
  done
}

wait_action() {
  local action="$1" timeout="${2:-90}" started
  started=$(date +%s)
  while true; do
    if ros2 action list 2>/dev/null | grep -qx "$action"; then return 0; fi
    [ $(( $(date +%s) - started )) -ge "$timeout" ] && return 1
    sleep 1
  done
}

wait_idle() {
  # Wait until the task manager has no active skill and no queued job.
  local timeout="${1:-180}" started status
  started=$(date +%s)
  while true; do
    status="$(timeout 4 ros2 topic echo --once /arv/status 2>/dev/null || true)"
    if printf '%s' "$status" | grep -qE '"active_skill"[[:space:]]*:[[:space:]]*"idle"' &&
       printf '%s' "$status" | grep -qE '"queued_jobs"[[:space:]]*:[[:space:]]*0'; then
      return 0
    fi
    [ $(( $(date +%s) - started )) -ge "$timeout" ] && return 1
    sleep 2
  done
}

order() {
  # order <label> <expected-regex> <wait-seconds> <text>
  local label="$1" pattern="$2" wait_s="$3" text="$4"
  local tmp
  tmp="$(mktemp)"
  timeout -k 3 $(( wait_s + 30 )) \
    ros2 run arv_core arv_console --once "$text" --wait "$wait_s" >"$tmp" 2>&1
  echo "=== $label :: $text" >>"$LOG"
  cat "$tmp" >>"$LOG"
  if grep -qE "$pattern" "$tmp"; then
    pass "$label"
  else
    fail "$label" "pattern '$pattern' not found for '$text'"
  fi
  rm -f "$tmp"
}

ground_truth() {
  gz model -m burger -p 2>/dev/null | tr '\n' ' '
}

pose_check() {
  local label="$1" gt odom
  gt="$(ground_truth)"
  odom="$(ros2 topic echo --once --field pose.pose.position /odom 2>/dev/null | tr '\n' ' ')"
  echo "=== $label ground truth: $gt" >>"$LOG"
  echo "=== $label odom: $odom" >>"$LOG"
  if GT="$gt" ODOM="$odom" SITE="$SITE" /usr/bin/python3 - <<'EOF' >>"$LOG" 2>&1
import math, os, re, yaml
gt = os.environ["GT"]
site = yaml.safe_load(open(os.environ["SITE"]))
sx, sy = site["start_world"][:2]
triples = []
for block in re.findall(r"\[([^\]]+)\]", gt):
    try:
        values = [float(value) for value in block.split()]
    except ValueError:
        continue
    if len(values) == 3:
        triples.append(values)
if not triples or not os.environ["ODOM"].strip():
    print("POSE_CHECK incomplete")
    raise SystemExit(2)
gx, gy = triples[0][0] - sx, triples[0][1] - sy
values = [
    float(value)
    for value in re.findall(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", os.environ["ODOM"])
]
ox, oy = values[0], values[1]
error = math.hypot(gx - ox, gy - oy)
print(f"POSE_CHECK map_ground_truth=({gx:.3f}, {gy:.3f}) odom=({ox:.3f}, {oy:.3f}) error={error:.3f} m")
raise SystemExit(0 if error < 0.20 else 1)
EOF
  then
    pass "$label pose"
  else
    fail "$label pose" "ground truth and odometry differ"
  fi
}

echo "=== ARV headless navigation verification: $HOUSE" | tee -a "$LOG"
echo "ROS_DOMAIN_ID=$ROS_DOMAIN_ID GZ_PARTITION=$GZ_PARTITION" | tee -a "$LOG"

# ---------------------------------------------------------------- start stack
start_bg sim ros2 launch arv_bringup sim.launch.py "house:=$HOUSE" "site:=$SITE" gui:=false
wait_topic /scan 90 || { fail "sim" "no /scan"; exit 1; }
wait_topic /clock 15 || true
pass "simulation headless"

start_bg nav2 ros2 launch arv_bringup nav2.launch.py "house:=$HOUSE" "site:=$SITE" slam:=false
wait_topic /map 120 || { fail "nav2" "no /map"; exit 1; }
wait_action /navigate_to_pose 120 || { fail "nav2" "no action server"; exit 1; }
wait_topic /amcl_pose 60 || true
pass "AMCL + Nav2"

# CORTEX on a fixed port, started here so cleanup owns it.
if [ ! -x "$ARV_ROOT/cortex/.venv/bin/python" ]; then
  fail "cortex" "missing cortex/.venv"
  exit 1
fi
start_bg cortex "$ARV_ROOT/cortex/.venv/bin/python" "$ARV_ROOT/tools/cortex_service.py" \
  --port 8765 --run-dir "$ARV_ROOT/cortex/runs/cortex-v4-lite" \
  --site "$ARV_ROOT/cortex/configs/site_${HOUSE}.json"
sleep 6
start_bg arv ros2 launch arv_bringup arv.launch.py "house:=$HOUSE" "site:=$SITE" autostart_cortex:=false
wait_topic /arv/status 90 || { fail "arv" "no /arv/status"; exit 1; }
wait_topic /arv/bridge_status 60 || { fail "arv" "no /arv/bridge_status"; exit 1; }
sleep 4
pass "ARV stack"

# --------------------------------------------------------------- one way trips
order "status" "STATUS: ok" 4 "¿dónde estás?"
pose_check "start"

order "goto sala (home -> sala)" "GOTO: ok" 150 "ve a la sala"
wait_idle 180 || true
order "goto baño (sala -> baño)" "GOTO: ok" 180 "ve al baño"
wait_idle 180 || true
order "return home (baño -> home)" "RETURN_HOME: ok" 180 "volvé"
wait_idle 180 || true
pose_check "round trip"

# ------------------------------------------- two directions in a single order
SEQ_TMP="$(mktemp)"
timeout -k 3 320 ros2 run arv_core arv_console --once "ve a la sala y luego al baño" \
  --wait 280 >"$SEQ_TMP" 2>&1
echo "=== sequence sala then baño" >>"$LOG"
cat "$SEQ_TMP" >>"$LOG"
SEQ_OK=1
grep -qE "2 step\(s\): \['GOTO', 'GOTO'\]" "$SEQ_TMP" || SEQ_OK=0
[ "$(grep -cF '[result] GOTO: ok' "$SEQ_TMP")" -ge 2 ] || SEQ_OK=0
if [ "$SEQ_OK" -eq 1 ]; then
  pass "sequence executed both destinations in order"
else
  fail "sequence executed both destinations in order" "expected a 2-step plan and two GOTO results"
fi
rm -f "$SEQ_TMP"
wait_idle 120 || true
order "return home after sequence" "RETURN_HOME: ok" 150 "volvé"
wait_idle 180 || true
# ------------------------------------------------- dynamic obstacle detour
# A 0.10 m cylinder at map (-0.88, -1.81), on the home -> baño route and
# absent from the reference map: the robot must see it and replan.
OBSTACLE_X="$(/usr/bin/python3 -c "print(4.21-0.88)")"
OBSTACLE_Y="$(/usr/bin/python3 -c "print(3.74-1.81)")"
SPAWN_OUT="$ARV_RUN_DIR/spawn.log"
gz service -s "/world/arv_${HOUSE}/create" \
  --reqtype gz.msgs.EntityFactory --reptype gz.msgs.Boolean --timeout 5000 \
  --req "sdf: '<sdf version=\"1.11\"><model name=\"verification_obstacle\"><static>true</static><pose>${OBSTACLE_X} ${OBSTACLE_Y} 0.25 0 0 0</pose><link name=\"link\"><collision name=\"collision\"><geometry><cylinder><radius>0.10</radius><length>0.5</length></cylinder></geometry></collision><visual name=\"visual\"><geometry><cylinder><radius>0.10</radius><length>0.5</length></cylinder></geometry><material><diffuse>0.9 0.1 0.1 1</diffuse></material></visual></link></model></sdf>'" \
  >"$SPAWN_OUT" 2>&1
cat "$SPAWN_OUT" >>"$LOG"
if grep -q "data: true" "$SPAWN_OUT"; then
  pass "obstacle spawned"
else
  fail "obstacle spawned" "gz service did not confirm"
fi

order "goto baño around dynamic obstacle" "GOTO: ok" 180 "ve al baño"
wait_idle 180 || true
if grep -qE "dynamic obstacle at .*replanning" "$LOG"; then
  pass "LiDAR obstacle replanned"
else
  fail "LiDAR obstacle replanned" "no dynamic obstacle log line"
fi
pose_check "dynamic detour"

# ------------------------------------------------------------- STOP latency
timeout -k 2 12 ros2 run arv_core arv_console --once "ve al dormitorio 2" --wait 3 >>"$LOG" 2>&1 || true
sleep 5
order "STOP" "stopped" 4 "pará"
LATENCY="$(grep -E "STOP: zero velocity" "$LOG" | tail -1 | sed -E 's/.*in ([0-9.]+) ms.*/\1/')"
if [ -n "${LATENCY:-}" ] && awk -v value="$LATENCY" 'BEGIN { exit !(value < 100) }'; then
  pass "STOP latency ${LATENCY} ms"
else
  fail "STOP latency" "measured '${LATENCY:-missing}' ms"
fi

# --------------------------------------------------------- contact evidence
if grep -q "contact-level" "$LOG"; then
  fail "no contact-level LiDAR clearance" "found a step below 0.14 m"
else
  pass "no contact-level LiDAR clearance"
fi

# ---------------------------------------------------------------- teardown
stop_own
trap - EXIT
sleep 5
if ros2 topic list 2>/dev/null | grep -qx "/scan"; then
  fail "own simulation stopped" "/scan is still published"
else
  pass "own simulation stopped"
fi

if [ "$FAIL" -eq 0 ]; then
  printf '[verify] RESULT: PASS\n' | tee -a "$LOG" "$RESULTS"
else
  printf '[verify] RESULT: FAIL\n' | tee -a "$LOG" "$RESULTS"
fi
exit "$FAIL"
