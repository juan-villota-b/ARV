#!/usr/bin/env bash
# Shared environment for every ARV script. Source it, do not execute it.
set -u

ARV_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export ARV_ROOT

# ROS setup scripts reference optional variables; `set -u` would abort here.
set +u
# shellcheck disable=SC1091
source /opt/ros/lyrical/setup.bash
if [ -f "$ARV_ROOT/install/setup.bash" ]; then
  # shellcheck disable=SC1091
  source "$ARV_ROOT/install/setup.bash"
fi
set -u

export TURTLEBOT3_MODEL=burger
export GZ_SIM_RESOURCE_PATH="/opt/ros/lyrical/share/turtlebot3_gazebo/models${GZ_SIM_RESOURCE_PATH:+:$GZ_SIM_RESOURCE_PATH}"
export RCUTILS_COLORIZED_OUTPUT=1
export ARV_RUN_DIR="${ARV_RUN_DIR:-/tmp/opencode/arv}"
mkdir -p "$ARV_RUN_DIR"

arv_log() { printf '[arv] %s\n' "$*"; }
arv_die() { printf '[arv] ERROR: %s\n' "$*" >&2; exit 1; }

arv_start_bg() {
  local name="$1"
  shift
  setsid "$@" >"$ARV_RUN_DIR/$name.log" 2>&1 &
  local pid=$!
  sleep 0.3
  local pgid
  pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d ' ')"
  printf '%s\n' "${pgid:-$pid}" >"$ARV_RUN_DIR/$name.pgid"
  printf '%s\n' "$pid" >"$ARV_RUN_DIR/$name.pid"
  printf '%s' "${pgid:-$pid}"
}

arv_wait_topic() {
  local topic="$1" timeout="${2:-60}" started
  started=$(date +%s)
  while true; do
    if ros2 topic list 2>/dev/null | grep -qx "$topic"; then
      return 0
    fi
    if [ $(( $(date +%s) - started )) -ge "$timeout" ]; then
      return 1
    fi
    sleep 0.5
  done
}

arv_wait_action() {
  local action="$1" timeout="${2:-90}" started
  started=$(date +%s)
  while true; do
    # `ros2 action list` prints the name with a leading slash.
    if ros2 action list 2>/dev/null | grep -qx "$action"; then
      return 0
    fi
    if [ $(( $(date +%s) - started )) -ge "$timeout" ]; then
      return 1
    fi
    sleep 1
  done
}

arv_site_for() {
  local house="$1"
  printf '%s/sites/site_%s.yaml' "$ARV_ROOT" "$house"
}
