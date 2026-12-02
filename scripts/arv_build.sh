#!/usr/bin/env bash
# Build the workspace and run the pure-Python core tests.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

cd "$ARV_ROOT"
arv_log "colcon build"
colcon build --symlink-install --event-handlers console_direct+
set +u
# shellcheck disable=SC1091
source "$ARV_ROOT/install/setup.bash"
set -u
arv_log "core unit tests"
PYTHONPATH="$ARV_ROOT/src/arv_core:$ARV_ROOT/src/arv_explore${PYTHONPATH:+:$PYTHONPATH}" \
  /usr/bin/python3 -m unittest discover -s "$ARV_ROOT/test" -v
arv_log "build + tests OK"
