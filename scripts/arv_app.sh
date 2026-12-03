#!/usr/bin/env bash
# GUI-first launcher: opens ARV Studio with ROS and the workspace sourced.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

# The GUI and the exploration backend must share one ROS domain. Use the
# standard ROS domain 0 by default so the GUI can also attach to a demo that
# is already running from scripts/arv_demo.sh.
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-0}"
export ARV_EXPLORE_DOMAIN_ID="${ARV_EXPLORE_DOMAIN_ID:-$ROS_DOMAIN_ID}"

exec python3 "$ARV_ROOT/tools/arv_app.py"
