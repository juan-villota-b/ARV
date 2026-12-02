#!/usr/bin/env bash
# Map a house end to end: Gazebo + SLAM + Nav2 + room route + map_saver.
#
#   scripts/arv_mapping.sh [house]
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

HOUSE="${1:-msd-040a1411-piso-compacto}"
SITE="$(arv_site_for "$HOUSE")"
SLAM_PREFIX="$ARV_ROOT/maps/${HOUSE}_slam"

[ -f "$SITE" ] || arv_die "site not found: $SITE"
[ -f "$ARV_ROOT/src/arv_bringup/worlds/$HOUSE.sdf" ] || arv_die "world not found for $HOUSE (run tools/plan2world.py)"

arv_log "mapping $HOUSE (site $SITE)"
"$SCRIPT_DIR/arv_sim.sh" start "$HOUSE"
trap '"$SCRIPT_DIR/arv_kill.sh" --quiet' INT TERM
# House 1 has enough features for SLAM + Nav2. Houses 2/3 use the deterministic
# odom + A* route so an empty SLAM map cannot block the first goal.
if [ "$HOUSE" = "msd-040a1411-piso-compacto" ]; then
  MAP_PARAMS="$ARV_ROOT/src/arv_bringup/config/nav2_mapping.yaml"
  ROUTE_ARGS=(-p "use_nav2:=true")
else
  MAP_PARAMS="$ARV_ROOT/src/arv_bringup/config/nav2_mapping_odom.yaml"
  ROUTE_ARGS=(-p "use_nav2:=false")
fi
"$SCRIPT_DIR/arv_nav.sh" start "$HOUSE" --slam --params="$MAP_PARAMS"

arv_log "running room route (this drives the robot)"
set +e
timeout 900 ros2 run arv_explore map_route --ros-args \
  -p "site_path:=$SITE" -p "use_sim_time:=true" "${ROUTE_ARGS[@]}"
ROUTE_CODE=$?
set -e

if [ "$ROUTE_CODE" -ne 0 ]; then
  arv_log "route failed with code $ROUTE_CODE; see $ARV_RUN_DIR/route.log"
fi

arv_log "saving SLAM map to $SLAM_PREFIX"
set +e
timeout 60 ros2 run nav2_map_server map_saver_cli -f "$SLAM_PREFIX" --ros-args \
  -p use_sim_time:=true -p save_map_timeout:=20.0
SAVE_CODE=$?
set -e

"$SCRIPT_DIR/arv_kill.sh" --quiet
trap - INT TERM

if [ "$SAVE_CODE" -ne 0 ] || [ ! -f "$SLAM_PREFIX.yaml" ]; then
  arv_die "map_saver failed (code $SAVE_CODE)"
fi

"$ARV_ROOT/cortex/.venv/bin/python" "$ARV_ROOT/tools/map_info.py" "$SLAM_PREFIX.yaml" \
  --render "$ARV_ROOT/docs/maps/${HOUSE}_slam.png" || true

if [ "$ROUTE_CODE" -ne 0 ]; then
  arv_log "route incomplete; keeping the existing map for AMCL"
  arv_die "mapping route incomplete (code $ROUTE_CODE)"
fi

# A coherent but rotated SLAM map is worse than the reference map for AMCL.
# The quality check reads the wall direction; only an axis-aligned map replaces
# the map used by Nav2/AMCL.
if "$ARV_ROOT/cortex/.venv/bin/python" "$ARV_ROOT/tools/map_quality.py" "$SLAM_PREFIX.yaml"; then
  cp "$SLAM_PREFIX.pgm" "$ARV_ROOT/maps/$HOUSE.pgm"
  sed "s/${HOUSE}_slam.pgm/${HOUSE}.pgm/" "$SLAM_PREFIX.yaml" > "$ARV_ROOT/maps/$HOUSE.yaml"
  arv_log "SLAM map aligned; using it for AMCL: $ARV_ROOT/maps/$HOUSE.yaml"
else
  if [ -f "$ARV_ROOT/maps/${HOUSE}_gt.yaml" ]; then
    cp "$ARV_ROOT/maps/${HOUSE}_gt.pgm" "$ARV_ROOT/maps/$HOUSE.pgm"
    sed "s/${HOUSE}_gt.pgm/${HOUSE}.pgm/" "$ARV_ROOT/maps/${HOUSE}_gt.yaml" > "$ARV_ROOT/maps/$HOUSE.yaml"
    arv_log "SLAM map rotated; keeping ground-truth map for AMCL"
  else
    arv_die "SLAM map not aligned and no ground-truth fallback"
  fi
fi
arv_log "SLAM evidence: $SLAM_PREFIX.yaml | AMCL map: $ARV_ROOT/maps/$HOUSE.yaml"
