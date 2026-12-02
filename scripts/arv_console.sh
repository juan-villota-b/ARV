#!/usr/bin/env bash
# Interactive Spanish console against a running ARV demo.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"
exec ros2 run arv_core arv_console "$@"
