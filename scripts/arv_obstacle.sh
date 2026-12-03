#!/usr/bin/env bash
# Spawn or remove a square "wardrobe" obstacle in the running Gazebo world.
#
#   scripts/arv_obstacle.sh add X Y [SIZE] [HEIGHT] [NAME]
#   scripts/arv_obstacle.sh remove NAME
#
# X Y are map coordinates (the same frame as the red /arv/route line); the
# script adds the house start_world from sites/site_<house>.yaml. Use
#   scripts/arv_obstacle.sh add --world WX WY ...
# for Gazebo world coordinates instead.
#
# The box is static, visible (no visibility_flags), with collision: the LiDAR
# sees it, Nav2's obstacle layer marks it and the task manager replans
# /arv/route around it in real time.
set -u
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "$SCRIPT_DIR/arv_env.sh"

COMMAND="${1:-add}"
shift || true
HOUSE="${ARV_HOUSE:-msd-040a1411-piso-compacto}"
WORLD_COORDS="false"
POSITIONAL=()
for arg in "$@"; do
  case "$arg" in
    --house=*) HOUSE="${arg#--house=}" ;;
    --world) WORLD_COORDS="true" ;;
    --help|-h) COMMAND="help" ;;
    --*) arv_die "unknown flag $arg" ;;
    # Las coordenadas negativas (-0.55) son posicionales, no flags.
    *) POSITIONAL+=("$arg") ;;
  esac
done

WORLD="arv_${HOUSE}"
SITE="$ARV_ROOT/sites/site_${HOUSE}.yaml"
# gz sim 10's /remove service answers true but does not delete the model, so
# "remove" parks it far below the world instead. A registry keeps the names.
REGISTRY="$ARV_RUN_DIR/obstacles.txt"
touch "$REGISTRY"

start_world() {
  /usr/bin/python3 - "$SITE" <<'PY'
import sys
from pathlib import Path
import yaml
path = Path(sys.argv[1])
if not path.exists():
    print("0 0 0")
    raise SystemExit
data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
start = data.get("start_world") or [0.0, 0.0, 0.0]
print(*(float(v) for v in start[:3]))
PY
}

case "$COMMAND" in
  add)
    X="${POSITIONAL[0]:?usage: arv_obstacle.sh add X Y [SIZE] [HEIGHT] [NAME]}"
    Y="${POSITIONAL[1]:?usage: arv_obstacle.sh add X Y [SIZE] [HEIGHT] [NAME]}"
    SIZE="${POSITIONAL[2]:-0.60}"
    HEIGHT="${POSITIONAL[3]:-1.80}"
    NAME="${POSITIONAL[4]:-armario_$$}"
    read -r SX SY _SYAW <<<"$(start_world)"
    if [ "$WORLD_COORDS" = "true" ]; then
      WX="$X"
      WY="$Y"
    else
      WX="$(/usr/bin/python3 -c "print(float('$SX') + float('$X'))")"
      WY="$(/usr/bin/python3 -c "print(float('$SY') + float('$Y'))")"
    fi
    Z="$(/usr/bin/python3 -c "print(float('$HEIGHT') / 2.0)")"
    SDF="<sdf version=\"1.11\"><model name=\"${NAME}\"><static>true</static><pose>${WX} ${WY} ${Z} 0 0 0</pose><link name=\"link\"><collision name=\"collision\"><geometry><box><size>${SIZE} ${SIZE} ${HEIGHT}</size></box></geometry></collision><visual name=\"visual\"><geometry><box><size>${SIZE} ${SIZE} ${HEIGHT}</size></box></geometry><material><diffuse>0.42 0.28 0.16 1</diffuse></material></visual></link></model></sdf>"
    arv_log "spawning ${NAME} (${SIZE}x${SIZE}x${HEIGHT} m) at world (${WX}, ${WY}) / map (${X}, ${Y})"
    OUT="$ARV_RUN_DIR/obstacle_${NAME}.log"
    gz service -s "/world/${WORLD}/create" \
      --reqtype gz.msgs.EntityFactory --reptype gz.msgs.Boolean --timeout 5000 \
      --req "sdf: '${SDF}'" >"$OUT" 2>&1
    if grep -q "data: true" "$OUT"; then
      grep -qxF "$NAME" "$REGISTRY" || printf '%s\n' "$NAME" >>"$REGISTRY"
      arv_log "obstacle ${NAME} spawned"
    else
      arv_log "could not spawn ${NAME}; see $OUT"
      exit 1
    fi
    ;;
  remove|clear)
    if [ "$COMMAND" = "clear" ]; then
      NAMES="$(cat "$REGISTRY")"
      [ -n "$NAMES" ] || { arv_log "no hay armarios"; exit 0; }
    else
      NAME="${POSITIONAL[0]:?usage: arv_obstacle.sh remove NAME (o clear)}"
      NAMES="$NAME"
    fi
    for NAME in $NAMES; do
      OUT="$ARV_RUN_DIR/obstacle_remove_${NAME}.log"
      gz service -s "/world/${WORLD}/set_pose" \
        --reqtype gz.msgs.Pose --reptype gz.msgs.Boolean --timeout 5000 \
        --req "name: '${NAME}' position: {x: 100, y: 100, z: -50}" >"$OUT" 2>&1
      if grep -q "data: true" "$OUT"; then
        arv_log "obstacle ${NAME} removed (parked out of the world)"
        grep -vxF "$NAME" "$REGISTRY" >"$REGISTRY.tmp" || true
        mv "$REGISTRY.tmp" "$REGISTRY"
      else
        arv_log "could not remove ${NAME}; see $OUT"
        cat "$REGISTRY" | sed 's/^/  disponible: /'
      fi
    done
    ;;
  list)
    if [ -s "$REGISTRY" ]; then
      cat "$REGISTRY"
    else
      arv_log "no hay armarios"
    fi
    ;;
  help)
    sed -n '2,15p' "$0"
    ;;
  *)
    arv_die "usage: $0 {add|remove|clear|list} ..."
    ;;
esac
