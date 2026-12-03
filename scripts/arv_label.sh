#!/usr/bin/env bash
# Open the room labelling GUI on an explored map.
#
#   scripts/arv_label.sh <house> [map.yaml]
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

HOUSE="${1:-msd-040a1411-piso-compacto}"
MAP="${2:-$ARV_ROOT/maps/${HOUSE}_explored.yaml}"
[ -f "$MAP" ] || arv_die "map not found: $MAP (run scripts/arv_explore.sh $HOUSE first)"
SITE="$ARV_ROOT/sites/site_${HOUSE}_nombres.yaml"
CORTEX="$ARV_ROOT/cortex/configs/site_${HOUSE}_nombres.json"
exec python3 "$ARV_ROOT/tools/label_rooms.py" --map "$MAP" --house "$HOUSE" \
  --site "$SITE" --cortex "$CORTEX"
