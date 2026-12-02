#!/usr/bin/env bash
# Render a Gazebo screenshot of a generated house (server-side ogre2 camera).
#
#   scripts/arv_preview.sh <house> [output.png]
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

HOUSE="${1:-msd-040a1411-piso-compacto}"
OUTPUT="${2:-$ARV_ROOT/docs/maps/${HOUSE}_gazebo.png}"
WORLD="$ARV_ROOT/src/arv_bringup/worlds/$HOUSE.sdf"
[ -f "$WORLD" ] || arv_die "world not found: $WORLD"

"$SCRIPT_DIR/arv_kill.sh" --quiet
mkdir -p "$ARV_RUN_DIR" "$(dirname "$OUTPUT")"
PREVIEW_WORLD="$ARV_RUN_DIR/preview_$HOUSE.sdf"
PPM="$ARV_RUN_DIR/preview_$HOUSE.ppm"
/usr/bin/python3 "$ARV_ROOT/tools/preview_world.py" "$WORLD" "$PREVIEW_WORLD" >/dev/null

set +u
setsid gz sim -s -r --render-engine-server ogre2 "$PREVIEW_WORLD" \
  >"$ARV_RUN_DIR/preview_gz.log" 2>&1 &
GZ_PID=$!
set -u
echo "$GZ_PID" >"$ARV_RUN_DIR/preview_gz.pid"

for _ in $(seq 1 40); do
  if gz topic -l 2>/dev/null | grep -qx "/preview"; then break; fi
  sleep 0.5
done
if ! gz topic -l 2>/dev/null | grep -qx "/preview"; then
  tail -20 "$ARV_RUN_DIR/preview_gz.log" >&2 || true
  arv_die "preview camera did not start"
fi

set +u
setsid ros2 run ros_gz_image image_bridge /preview >"$ARV_RUN_DIR/image_bridge.log" 2>&1 &
BRIDGE_PID=$!
set -u
sleep 3
timeout 45 /usr/bin/python3 "$ARV_ROOT/tools/save_image.py" /preview "$PPM"
SAVE_CODE=$?

kill -9 -- "-$GZ_PID" 2>/dev/null || kill -9 "$GZ_PID" 2>/dev/null || true
kill -9 -- "-$BRIDGE_PID" 2>/dev/null || kill -9 "$BRIDGE_PID" 2>/dev/null || true
pkill -9 -f "tools/save_image.py" 2>/dev/null || true
sleep 0.5

if [ "$SAVE_CODE" -ne 0 ] || [ ! -s "$PPM" ]; then
  arv_die "no image captured (code $SAVE_CODE); see $ARV_RUN_DIR/preview_gz.log"
fi
convert "$PPM" "$OUTPUT"
rm -f "$PPM"
arv_log "gazebo preview: $OUTPUT"
