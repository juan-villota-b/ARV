#!/usr/bin/env bash
# Kill every process that belongs to an ARV simulation, at the root.
#
# This is mandatory between Gazebo runs: the simulation server, GUI, bridges,
# Nav2 lifecycle nodes, SLAM, RViz and the ARV nodes can survive a Ctrl-C and
# keep ports/topics busy. `--process-only` is used by the launch shutdown hook.
set -u

MODE="${1:-verify}"
RUN_DIR="${ARV_RUN_DIR:-/tmp/opencode/arv}"

kill_pg() {
  local file="$1" pgid
  [ -f "$file" ] || return 0
  pgid="$(cat "$file" 2>/dev/null || true)"
  if [ -n "${pgid:-}" ]; then
    kill -9 -- "-$pgid" 2>/dev/null || true
  fi
  rm -f "$file"
}

if [ -d "$RUN_DIR" ]; then
  for file in "$RUN_DIR"/*.pgid; do
    [ -e "$file" ] || continue
    kill_pg "$file"
  done
fi

# Exact process patterns. `pkill` does not match itself, and these strings do
# not appear in this script's command line.
PATTERNS=(
  "gz-sim"
  "lib/ros_gz_sim"
  "parameter_bridge"
  "image_bridge"
  "ros_gz_image"
  "ros_gz_bridge"
  "robot_state_publisher"
  "rviz2"
  "slam_toolbox"
  "nav2_amcl"
  "nav2_map_server"
  "nav2_bt_navigator"
  "nav2_controller"
  "nav2_planner"
  "nav2_behaviors"
  "nav2_waypoint_follower"
  "nav2_velocity_smoother"
  "nav2_lifecycle_manager"
  "nav2_collision_monitor"
  "nav2_smoother"
  "nav2_docking"
  "nav2_route"
  "ros2 launch arv_bringup"
  "ros2 launch arv_explore"
  "exploration_sim.launch.py"
  "online_async_launch.py"
  "ros2 launch nav2_bringup"
  "ros2 launch slam_toolbox"
  "ros2 launch turtlebot3_gazebo"
  "ros2 run nav2_map_server"
  "ros2 run arv_core"
  "ros2 run arv_explore"
  # `pkill -f "ros2 run ..."` kills the CLI wrapper but leaves the actual
  # executable alive; these are the installed node binaries.
  "lib/arv_explore/explore"
  "lib/arv_core/"
  "lib/arv_bringup/"
  "cortex_bridge"
  "task_manager"
  "cortex_service.py"
  "map_route"
  "arv_console"
)

is_protected() {
  # An isolated session exports ARV_PROTECT=1; a global cleanup from another
  # experiment must not kill it.
  tr '\0' '\n' < "/proc/$1/environ" 2>/dev/null | grep -qx "ARV_PROTECT=1"
}

for pattern in "${PATTERNS[@]}"; do
  for pid in $(pgrep -f "$pattern" 2>/dev/null || true); do
    [ "$pid" = "$$" ] && continue
    if is_protected "$pid"; then
      continue
    fi
    kill -9 "$pid" 2>/dev/null || true
  done
done

sleep 0.4

ALIVE=""
for pid in $(pgrep -f "gz-sim" 2>/dev/null || true); do
  if ! is_protected "$pid"; then
    ALIVE="$ALIVE $pid"
  fi
done
if [ -n "$ALIVE" ]; then
  echo "[arv] WARNING: Gazebo processes still alive:$ALIVE" >&2
  [ "$MODE" = "--process-only" ] && exit 0
  exit 1
fi

[ "$MODE" = "--quiet" ] || echo "[arv] simulation processes cleared"
exit 0
