#!/usr/bin/env bash
# Start Nav2 for a house: SLAM when mapping, AMCL when navigating.
#
#   scripts/arv_nav.sh start [house] [--slam]
#   scripts/arv_nav.sh stop
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

COMMAND="${1:-start}"
shift || true
HOUSE="msd-040a1411-piso-compacto"
SLAM="false"
MAP=""
PARAMS=""
for arg in "$@"; do
  case "$arg" in
    --slam) SLAM="true" ;;
    --map=*) MAP="${arg#--map=}" ;;
    --params=*) PARAMS="${arg#--params=}" ;;
    -*) arv_die "unknown flag $arg" ;;
    *) HOUSE="$arg" ;;
  esac
done
SITE="$(arv_site_for "$HOUSE")"

case "$COMMAND" in
  start)
    arv_log "starting Nav2 house=$HOUSE slam=$SLAM"
    NAV_ARGS=("house:=$HOUSE" "site:=$SITE" "slam:=$SLAM")
    if [ -n "$MAP" ]; then
      NAV_ARGS+=("map:=$MAP")
    fi
    if [ -n "$PARAMS" ]; then
      NAV_ARGS+=("params_file:=$PARAMS")
    fi
    arv_start_bg nav2 ros2 launch arv_bringup nav2.launch.py "${NAV_ARGS[@]}" >/dev/null
    if [ "$SLAM" = "true" ]; then
      arv_wait_topic /map 90 || arv_die "SLAM did not publish /map; see $ARV_RUN_DIR/nav2.log"
    else
      arv_wait_topic /map 90 || arv_die "AMCL/map_server did not publish /map; see $ARV_RUN_DIR/nav2.log"
    fi
    arv_wait_action /navigate_to_pose 90 || arv_die "Nav2 action server did not start; see $ARV_RUN_DIR/nav2.log"
    arv_log "Nav2 ready (log: $ARV_RUN_DIR/nav2.log)"
    ;;
  stop)
    "$SCRIPT_DIR/arv_kill.sh"
    ;;
  *)
    arv_die "usage: $0 {start|stop} [house] [--slam] [--map=FILE]"
    ;;
esac
