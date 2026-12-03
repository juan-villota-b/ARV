#!/usr/bin/env bash
# GUI-first launcher: opens ARV Studio with ROS and the workspace sourced.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

# One domain for the whole integrated flow. 47 is the exploration default, so
# the app sees the live /map of scripts/arv_flow.sh explore (and the navigation
# stack it launches inherits the same domain).
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-47}"
export ARV_EXPLORE_DOMAIN_ID="${ARV_EXPLORE_DOMAIN_ID:-$ROS_DOMAIN_ID}"

exec python3 "$ARV_ROOT/tools/arv_app.py"
