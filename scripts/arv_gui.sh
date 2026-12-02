#!/usr/bin/env bash
# Reopen only the Gazebo GUI and attach to the running simulation server.
# Closing this window no longer stops the robot/Nav2/ARV stack.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"
exec gz sim -g -v2
