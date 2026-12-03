#!/usr/bin/env bash
# One command for the complete ARV flow:
#   explore unknown house -> label rooms -> navigate -> patrol every room.
#
#   scripts/arv_all.sh [house] [timeout_s]
#
# Defaults: msd-040a1411-piso-compacto, 1800 s.
# The exploration opens RViz, then the labelling GUI appears. Close the GUI
# after saving the names and the robot starts navigating on the explored map.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

HOUSE="${1:-msd-040a1411-piso-compacto}"
TIMEOUT="${2:-1800}"

if [ "${ARV_SKIP_BUILD:-0}" != "1" ]; then
  arv_log "building and testing the workspace once"
  bash "$SCRIPT_DIR/arv_build.sh"
fi

exec bash "$SCRIPT_DIR/arv_flow.sh" all "$HOUSE" --timeout="$TIMEOUT"
