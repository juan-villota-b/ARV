#!/usr/bin/env bash
# Start/stop the ARV Gazebo simulation. Always kills stale processes first.
#
#   scripts/arv_sim.sh start [house] [--gui]
#   scripts/arv_sim.sh stop
#   scripts/arv_sim.sh status
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

COMMAND="${1:-start}"
shift || true
HOUSE="msd-040a1411-piso-compacto"
GUI="false"
for arg in "$@"; do
  case "$arg" in
    --gui) GUI="true" ;;
    -*) arv_die "unknown flag $arg" ;;
    *) HOUSE="$arg" ;;
  esac
done
SITE="$(arv_site_for "$HOUSE")"

case "$COMMAND" in
  start)
    "$SCRIPT_DIR/arv_kill.sh" --quiet
    arv_log "starting house=$HOUSE gui=$GUI"
    arv_start_bg sim ros2 launch arv_bringup sim.launch.py "house:=$HOUSE" "site:=$SITE" "gui:=$GUI" >/dev/null
    if ! arv_wait_topic /scan 75; then
      arv_die "Gazebo did not publish /scan; see $ARV_RUN_DIR/sim.log"
    fi
    arv_wait_topic /clock 10 || true
    arv_log "simulation ready (log: $ARV_RUN_DIR/sim.log)"
    ;;
  stop)
    "$SCRIPT_DIR/arv_kill.sh"
    ;;
  status)
    if pgrep -af "gz-sim" >/dev/null 2>&1; then
      arv_log "Gazebo processes:"
      pgrep -af "gz-sim" || true
    else
      arv_log "no Gazebo processes"
    fi
    ros2 topic list 2>/dev/null | grep -E "^/(scan|odom|clock|cmd_vel)$" || true
    ;;
  *)
    arv_die "usage: $0 {start|stop|status} [house] [--gui]"
    ;;
esac
