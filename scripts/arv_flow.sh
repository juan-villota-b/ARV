#!/usr/bin/env bash
# One flow for the whole ARV demo: explore -> name -> navigate -> patrol.
#
#   scripts/arv_flow.sh explore  [house] [timeout] [--rviz] [--gui]
#   scripts/arv_flow.sh label    [house]
#   scripts/arv_flow.sh navigate [house] [--gui]
#   scripts/arv_flow.sh patrol   [house] [repetitions]
#   scripts/arv_flow.sh all      [house] [timeout]
#   scripts/arv_flow.sh stop
#
# --rviz abre RViz con /map, /scan, TF y /arv/route; --gui abre el cliente de
# Gazebo para ver el robot. En explore los dos muestran el mapeo en vivo.
#
# The explored map is maps/<house>_explored.yaml and the named site is
# sites/site_<house>_nombres.yaml. The reference map/site are never overwritten.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

COMMAND="${1:-help}"
shift || true
HOUSE="msd-040a1411-piso-compacto"
TIMEOUT="1800"
REPETITIONS="1"
RVIZ="true"
GUI="false"
POSITIONAL=()
for arg in "$@"; do
  case "$arg" in
    --no-rviz) RVIZ="false" ;;
    --rviz) RVIZ="true" ;;
    --gui) GUI="true" ;;
    --timeout=*) TIMEOUT="${arg#--timeout=}" ;;
    -*) arv_die "unknown flag $arg" ;;
    *) POSITIONAL+=("$arg") ;;
  esac
done
if [ "${#POSITIONAL[@]}" -gt 0 ]; then HOUSE="${POSITIONAL[0]}"; fi
if [ "${#POSITIONAL[@]}" -gt 1 ]; then
  case "$COMMAND" in
    patrol) REPETITIONS="${POSITIONAL[1]}" ;;
    *) TIMEOUT="${POSITIONAL[1]}" ;;
  esac
fi

MAP="$ARV_ROOT/maps/${HOUSE}_explored.yaml"
SITE="$ARV_ROOT/sites/site_${HOUSE}_nombres.yaml"
CORTEX="$ARV_ROOT/cortex/configs/site_${HOUSE}_nombres.json"
RVIZ_CONFIG="$ARV_ROOT/install/arv_bringup/share/arv_bringup/rviz/arv.rviz"
[ -f "$RVIZ_CONFIG" ] || RVIZ_CONFIG="$ARV_ROOT/src/arv_bringup/rviz/arv.rviz"

start_rviz() {
  [ "$RVIZ" = "true" ] || return 0
  [ -n "${DISPLAY:-}" ] || { arv_log "RViz skipped: DISPLAY is empty"; return 0; }
  if pgrep -f "rviz2.*arv.rviz" >/dev/null 2>&1; then
    arv_log "RViz already open"
    return 0
  fi
  setsid rviz2 -d "$RVIZ_CONFIG" --ros-args -p use_sim_time:=true \
    >"$ARV_RUN_DIR/rviz_flow.log" 2>&1 &
  echo $! >"$ARV_RUN_DIR/rviz_flow.pid"
  arv_log "RViz: $RVIZ_CONFIG"
}

case "$COMMAND" in
  explore)
    [ -f "$ARV_ROOT/src/arv_bringup/worlds/${HOUSE}.sdf" ] || \
      arv_die "world not found for $HOUSE"
    "$SCRIPT_DIR/arv_kill.sh" --quiet
    # The explorer uses its own ROS domain (47); RViz must join that domain.
    ( export ROS_DOMAIN_ID="${ARV_EXPLORE_DOMAIN_ID:-47}"; start_rviz )
    arv_log "exploring $HOUSE (timeout ${TIMEOUT}s)"
    EXPLORE_ARGS=("$HOUSE" "--timeout=$TIMEOUT")
    [ "$GUI" = "true" ] && EXPLORE_ARGS+=(--gui)
    set +e
    bash "$SCRIPT_DIR/arv_explore.sh" "${EXPLORE_ARGS[@]}"
    CODE=$?
    set -e
    [ -f "$MAP" ] || arv_die "exploration did not save $MAP (code $CODE)"
    if [ -f "$MAP.ready" ]; then
      arv_log "explored map complete: $MAP"
    else
      arv_log "explored map saved but PARTIAL (code $CODE): $MAP"
    fi
    "$SCRIPT_DIR/arv_kill.sh" --quiet
    ;;
  label)
    [ -f "$MAP" ] || arv_die "no explored map: $MAP (run scripts/arv_flow.sh explore)"
    arv_log "opening room labelling GUI"
    bash "$SCRIPT_DIR/arv_label.sh" "$HOUSE"
    [ -f "$SITE" ] || arv_die "labels were not saved: $SITE"
    arv_log "named site ready: $SITE"
    ;;
  navigate)
    # Fall back to the current known map/site if the explored pair is absent.
    [ -f "$MAP" ] || MAP="$ARV_ROOT/maps/$HOUSE.yaml"
    [ -f "$SITE" ] || SITE="$(arv_site_for "$HOUSE")"
    [ -f "$MAP" ] || arv_die "no map for $HOUSE"
    [ -f "$SITE" ] || arv_die "no site for $HOUSE"
    arv_log "navigating on $MAP with $SITE"
    DEMO_ARGS=(start "$HOUSE" --site="$SITE" --map="$MAP")
    [ "$GUI" = "true" ] && DEMO_ARGS+=(--gui)
    bash "$SCRIPT_DIR/arv_demo.sh" "${DEMO_ARGS[@]}"
    start_rviz
    ;;
  patrol)
    [ -f "$SITE" ] || SITE="$(arv_site_for "$HOUSE")"
    [ -f "$SITE" ] || arv_die "no site for $HOUSE"
    arv_log "patrolling every named place x$REPETITIONS"
    python3 "$ARV_ROOT/tools/patrol_site.py" --site "$SITE" --repetitions "$REPETITIONS"
    ;;
  all)
    "$0" explore "$HOUSE" --timeout="$TIMEOUT"
    [ -f "$MAP.ready" ] || arv_die \
      "mapa parcial: no se nombra ni se navega hasta que la exploración termine sola (volvé a correr scripts/arv_flow.sh explore)"
    "$0" label "$HOUSE"
    "$0" navigate "$HOUSE"
    "$0" patrol "$HOUSE" "$REPETITIONS"
    arv_log "flow complete: explore, label, navigate, patrol"
    ;;
  stop)
    "$SCRIPT_DIR/arv_kill.sh"
    ;;
  help|--help|-h)
    sed -n '2,14p' "$0"
    ;;
  *)
    arv_die "usage: $0 {explore|label|navigate|patrol|all|stop} [house]"
    ;;
esac
