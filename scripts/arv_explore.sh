#!/usr/bin/env bash
# Explore a house with no prior map: Gazebo + SLAM + frontier law + map saver.
#
#   scripts/arv_explore.sh [house] [--label] [--timeout 900]
#
# Isolation: this script never calls scripts/arv_kill.sh (that kills every
# Gazebo on the machine, including other agents' runs). It starts every process
# in its own process group, uses its own ROS_DOMAIN_ID and GZ_PARTITION, and
# kills only its own groups on exit.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

HOUSE="msd-040a1411-piso-compacto"
LABEL="false"
GUI="false"
TIMEOUT="900"
for arg in "$@"; do
  case "$arg" in
    --label) LABEL="true" ;;
    --gui) GUI="true" ;;
    --timeout=*) TIMEOUT="${arg#--timeout=}" ;;
    -*) printf '[arv] unknown flag %s\n' "$arg" >&2; exit 2 ;;
    *) HOUSE="$arg" ;;
  esac
done

export ARV_RUN_DIR="${ARV_RUN_DIR:-/tmp/opencode/arv-explore-$$}"
export ROS_DOMAIN_ID="${ARV_EXPLORE_DOMAIN_ID:-47}"
export GZ_PARTITION="arv-explore-$$"
mkdir -p "$ARV_RUN_DIR"

# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

SITE="$(arv_site_for "$HOUSE")"
WORLD="$ARV_ROOT/src/arv_bringup/worlds/$HOUSE.sdf"
EXPLORED="$ARV_ROOT/maps/${HOUSE}_explored"
TRAJECTORY="$ARV_RUN_DIR/trajectory.jsonl"
[ -f "$WORLD" ] || arv_die "world not found: $WORLD (run tools/plan2world.py)"
if [ ! -f "$SITE" ]; then
  arv_log "site not found: $SITE; the robot starts at the world origin (pass a site to set the entrance)"
  SITE=""
fi

SIM_PGID=""
SLAM_PGID=""
cleanup() {
  local code=$?
  trap - INT TERM EXIT
  if [ -n "$SLAM_PGID" ]; then kill -9 -- "-$SLAM_PGID" 2>/dev/null || true; fi
  if [ -n "$SIM_PGID" ]; then kill -9 -- "-$SIM_PGID" 2>/dev/null || true; fi
  # A gz server can escape the launch process group. Kill only processes that
  # carry this run's partition, never another agent's simulation.
  for pid in $(pgrep -f "gz sim" 2>/dev/null || true); do
    if tr "\0" "\n" < "/proc/$pid/environ" 2>/dev/null | grep -qx "GZ_PARTITION=$GZ_PARTITION"; then
      kill -9 "$pid" 2>/dev/null || true
    fi
  done
  wait 2>/dev/null || true
  exit "$code"
}
trap cleanup INT TERM EXIT

arv_log "domain=$ROS_DOMAIN_ID partition=$GZ_PARTITION run=$ARV_RUN_DIR"
arv_log "starting Gazebo house=$HOUSE"
setsid ros2 launch arv_explore exploration_sim.launch.py \
  "house:=$HOUSE" "site:=$SITE" "gui:=$GUI" \
  >"$ARV_RUN_DIR/sim.log" 2>&1 &
SIM_PID=$!
SIM_PGID="$(ps -o pgid= -p "$SIM_PID" 2>/dev/null | tr -d ' ')"
[ -n "$SIM_PGID" ] || SIM_PGID="$SIM_PID"
arv_wait_topic /scan 90 || arv_die "Gazebo did not publish /scan (log: $ARV_RUN_DIR/sim.log)"
arv_log "Gazebo ready"

SLAM_PARAMS="$ARV_ROOT/src/arv_bringup/config/slam_mapping.yaml"
arv_log "starting SLAM"
setsid ros2 launch slam_toolbox online_async_launch.py \
  "use_sim_time:=true" "slam_params_file:=$SLAM_PARAMS" \
  >"$ARV_RUN_DIR/slam.log" 2>&1 &
SLAM_PID=$!
SLAM_PGID="$(ps -o pgid= -p "$SLAM_PID" 2>/dev/null | tr -d ' ')"
[ -n "$SLAM_PGID" ] || SLAM_PGID="$SLAM_PID"
arv_wait_topic /map 90 || arv_die "SLAM did not publish /map (log: $ARV_RUN_DIR/slam.log)"
arv_log "SLAM ready"

arv_log "exploring with frontier law (timeout ${TIMEOUT}s)"
# Any previous "complete" marker is stale now: this run will overwrite the map.
rm -f "$EXPLORED.ready"
set +e
timeout "$TIMEOUT" ros2 run arv_explore explore --ros-args \
  -p use_sim_time:=true \
  -p trajectory_path:="$TRAJECTORY" \
  -p max_runtime_s:="$((TIMEOUT - 10))" \
  -p min_frontier_cells:=4 \
  | tee "$ARV_RUN_DIR/explore.log"
EXPLORE_CODE=${PIPESTATUS[0]}
set -e

if [ "$EXPLORE_CODE" -ne 0 ]; then
  arv_log "exploration did not finish cleanly (code $EXPLORE_CODE); saving the partial map for evidence"
fi

arv_log "saving explored SLAM map to $EXPLORED.yaml"
set +e
timeout 60 ros2 run nav2_map_server map_saver_cli -f "$EXPLORED" --ros-args \
  -p use_sim_time:=true -p save_map_timeout:=20.0 2>&1 | tee "$ARV_RUN_DIR/map_saver.log"
SAVE_CODE=${PIPESTATUS[0]}
set -e
[ "$SAVE_CODE" -eq 0 ] && [ -f "$EXPLORED.yaml" ] || arv_die "map_saver failed (code $SAVE_CODE)"

mkdir -p "$ARV_ROOT/docs/evidence"
cp "$TRAJECTORY" "$ARV_ROOT/docs/evidence/exploration_${HOUSE}_trajectory.jsonl" 2>/dev/null || true
cp "$ARV_RUN_DIR/explore.log" "$ARV_ROOT/docs/evidence/exploration_${HOUSE}.log" 2>/dev/null || true

REFERENCE="$ARV_ROOT/maps/${HOUSE}_gt.yaml"
[ -f "$REFERENCE" ] || REFERENCE="$ARV_ROOT/maps/${HOUSE}.yaml"
if [ -f "$REFERENCE" ]; then
  arv_log "map quality (wall alignment) and coverage against $REFERENCE"
  python3 "$ARV_ROOT/tools/map_quality.py" "$EXPLORED.yaml" --json \
    >"$ARV_ROOT/docs/evidence/exploration_${HOUSE}_quality.json" 2>/dev/null || true
  python3 "$ARV_ROOT/tools/exploration_report.py" \
    --explored "$EXPLORED.yaml" \
    --reference "$REFERENCE" \
    --plan "$ARV_ROOT/maps/plans/${HOUSE}.json" \
    --trajectory "$TRAJECTORY" \
    --output "$ARV_ROOT/docs/evidence/exploration_${HOUSE}.json" \
    --markdown "$ARV_ROOT/docs/evidence/exploration_${HOUSE}.md"
fi

# The ready marker is the honest "this map is complete" signal for the GUI:
# it is written only when the explorer itself declared that no reachable
# frontier was left (exit code 0). A timeout or a kill leaves a partial map
# without the marker, so the interface never offers navigation on it.
READY="$EXPLORED.ready"
rm -f "$READY"
if [ "$EXPLORE_CODE" -eq 0 ]; then
  python3 - "$READY" "$HOUSE" "$EXPLORED.yaml" \
    "$ARV_ROOT/docs/evidence/exploration_${HOUSE}.json" <<'PY'
import json
import sys
import time
from pathlib import Path

marker, house, explored, report = sys.argv[1:5]
coverage = None
report_path = Path(report)
if report_path.exists():
    try:
        coverage = json.loads(report_path.read_text(encoding="utf-8")).get("coverage")
    except (OSError, json.JSONDecodeError):
        coverage = None
Path(marker).write_text(
    json.dumps(
        {
            "house": house,
            "map": explored,
            "done": True,
            "reason": "no reachable frontier left",
            "coverage": coverage,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
        indent=2,
    )
    + "\n",
    encoding="utf-8",
)
PY
  arv_log "explored map complete: $EXPLORED.yaml (marker $READY)"
else
  arv_log "explored map is PARTIAL (code $EXPLORE_CODE); no ready marker written"
fi
if [ "$LABEL" = "true" ]; then
  arv_log "opening the room labelling GUI"
  python3 "$ARV_ROOT/tools/label_rooms.py" --map "$EXPLORED.yaml" --house "$HOUSE"
fi
if [ "$EXPLORE_CODE" -ne 0 ]; then
  exit "$EXPLORE_CODE"
fi
