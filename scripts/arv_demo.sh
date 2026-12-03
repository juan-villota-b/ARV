#!/usr/bin/env bash
# Start the full demo: simulation + AMCL/Nav2 + CORTEX bridge + skill executor.
#
#   scripts/arv_demo.sh start [house] [--gui]
#   scripts/arv_demo.sh stop
#   scripts/arv_demo.sh status
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

COMMAND="${1:-start}"
shift || true
HOUSE="msd-040a1411-piso-compacto"
GUI="false"
SITE_OVERRIDE=""
MAP_OVERRIDE=""
for arg in "$@"; do
  case "$arg" in
    --gui) GUI="true" ;;
    --site=*) SITE_OVERRIDE="${arg#--site=}" ;;
    --map=*) MAP_OVERRIDE="${arg#--map=}" ;;
    -*) arv_die "unknown flag $arg" ;;
    *) HOUSE="$arg" ;;
  esac
done
SITE="${SITE_OVERRIDE:-$(arv_site_for "$HOUSE")}"
MAP="${MAP_OVERRIDE:-$ARV_ROOT/maps/$HOUSE.yaml}"

case "$COMMAND" in
  start)
    [ -f "$MAP" ] || arv_die "no map for $HOUSE (run scripts/arv_mapping.sh $HOUSE)"
    "$SCRIPT_DIR/arv_kill.sh" --quiet
    # Always start the simulation headless and open the Gazebo GUI as a
    # separate client. Closing the window can never take down Nav2/ARV.
    "$SCRIPT_DIR/arv_sim.sh" start "$HOUSE"
    if [ "$GUI" = "true" ]; then
      setsid bash "$SCRIPT_DIR/arv_gui.sh" >"$ARV_RUN_DIR/gui.log" 2>&1 &
      echo $! >"$ARV_RUN_DIR/gui.pid"
      arv_log "Gazebo GUI client started (close it and reopen with scripts/arv_gui.sh)"
    fi
    if [ -n "$MAP_OVERRIDE" ]; then
      "$SCRIPT_DIR/arv_nav.sh" start "$HOUSE" --map="$MAP_OVERRIDE"
    else
      "$SCRIPT_DIR/arv_nav.sh" start "$HOUSE"
    fi
    arv_log "starting ARV nodes"
    arv_start_bg arv ros2 launch arv_bringup arv.launch.py "house:=$HOUSE" "site:=$SITE" >/dev/null
    arv_wait_topic /arv/status 60 || arv_die "ARV stack did not start; see $ARV_RUN_DIR/arv.log"
    arv_wait_topic /arv/bridge_status 60 || arv_die "CORTEX bridge did not start; see $ARV_RUN_DIR/arv.log"
    arv_wait_topic /amcl_pose 30 || true
    sleep 3
    arv_log "demo ready for $HOUSE"
    arv_log "  console: scripts/arv_console.sh"
    arv_log "  one-shot: scripts/arv_console.sh --once \"ve a la sala\" --wait 40"
    arv_log "  stop all: scripts/arv_demo.sh stop"
    ;;
  stop)
    "$SCRIPT_DIR/arv_kill.sh"
    ;;
  status)
    pgrep -af "gz-sim|cortex_bridge|task_manager|cortex_service" || true
    ros2 topic list 2>/dev/null | grep -E "^/arv/|^/(scan|odom|map)$" || true
    ;;
  *)
    arv_die "usage: $0 {start|stop|status} [house]"
    ;;
esac
