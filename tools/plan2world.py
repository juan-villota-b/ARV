#!/usr/bin/env python3
"""Generate a Gazebo world, an occupancy map, a site and previews from a plan.

A plan is a small JSON description of a real floor plan: wall centerlines,
rooms and a start pose, all in meters (plan coordinates, +y north).

Outputs for ``maps/plans/<slug>.json``:
  src/arv_bringup/worlds/<slug>.sdf      Gazebo Sim world (walls + floors + lights)
  src/arv_bringup/materials/<slug>.png   floor texture with room names
  maps/<slug>.pgm / <slug>.yaml          ground-truth occupancy map (map frame)
  sites/site_<slug>.yaml                 named places in the map frame
  docs/maps/<slug>.png                   review preview

The map frame origin is the robot start pose (x, y, yaw), matching what SLAM
produces when the robot starts there. Wall/room coordinates are transformed
accordingly, so the same site works with a SLAM-built map.
"""

from __future__ import annotations

import argparse
import json
import math
import unicodedata
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RESOLUTION = 0.05
DEFAULT_WALL_HEIGHT = 2.5
DEFAULT_WALL_THICKNESS = 0.12
ROOM_COLORS = [
    (0.82, 0.55, 0.45),
    (0.55, 0.72, 0.55),
    (0.55, 0.65, 0.82),
    (0.85, 0.72, 0.45),
    (0.72, 0.60, 0.78),
    (0.50, 0.72, 0.78),
    (0.82, 0.78, 0.50),
    (0.78, 0.60, 0.68),
]


def load_plan(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        plan = json.load(handle)
    for key in ("slug", "walls", "rooms", "start"):
        if key not in plan:
            raise SystemExit(f"{path}: missing required key {key!r}")
    plan.setdefault("wall_height_m", DEFAULT_WALL_HEIGHT)
    plan.setdefault("wall_thickness_m", DEFAULT_WALL_THICKNESS)
    plan.setdefault("title", plan["slug"])
    return plan


def transform_factory(start: list[float]):
    x0, y0 = float(start[0]), float(start[1])
    yaw0 = float(start[2]) if len(start) > 2 else 0.0
    cos_a, sin_a = math.cos(-yaw0), math.sin(-yaw0)

    def to_map(x: float, y: float) -> tuple[float, float]:
        dx, dy = float(x) - x0, float(y) - y0
        return (cos_a * dx - sin_a * dy, sin_a * dx + cos_a * dy)

    def yaw_to_map(yaw: float) -> float:
        return math.atan2(math.sin(float(yaw) - yaw0), math.cos(float(yaw) - yaw0))

    return to_map, yaw_to_map


def bounds_of(plan: dict, margin: float = 0.8) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for x1, y1, x2, y2 in plan["walls"]:
        xs.extend((x1, x2))
        ys.extend((y1, y2))
    for room in plan["rooms"]:
        cx, cy = room["center"]
        w, h = room.get("size", [1.0, 1.0])
        xs.extend((cx - w / 2, cx + w / 2))
        ys.extend((cy - h / 2, cy + h / 2))
    xs.append(plan["start"][0])
    ys.append(plan["start"][1])
    return (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)


def _distance_point_segment(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def rasterize(
    plan: dict, to_map, resolution: float = RESOLUTION
) -> tuple[bytes, float, float, int, int]:
    """Rasterize walls + reachable free space in the map frame.

    Returns PGM bytes and the map metadata (origin x, origin y, width, height).
    """
    walls = []
    for x1, y1, x2, y2 in wall_segments(plan):
        mx1, my1 = to_map(x1, y1)
        mx2, my2 = to_map(x2, y2)
        walls.append((mx1, my1, mx2, my2))
    sx, sy = to_map(plan["start"][0], plan["start"][1])

    room_polys = []
    for room in plan["rooms"]:
        cx, cy = to_map(*room["center"])
        room_polys.append((cx, cy, room.get("size", [1, 1])))

    margins = 0.6
    xs = [value for wall in walls for value in (wall[0], wall[2])] + [sx]
    ys = [value for wall in walls for value in (wall[1], wall[3])] + [sy]
    for cx, cy, (w, h) in room_polys:
        xs.extend((cx - w / 2, cx + w / 2))
        ys.extend((cy - h / 2, cy + h / 2))
    min_x, max_x = min(xs) - margins, max(xs) + margins
    min_y, max_y = min(ys) - margins, max(ys) + margins
    width = int(math.ceil((max_x - min_x) / resolution))
    height = int(math.ceil((max_y - min_y) / resolution))

    grid = bytearray([205]) * (width * height)  # 205 = unknown in ROS convention
    half = float(plan["wall_thickness_m"]) / 2.0 + 0.01

    def cell_of(x: float, y: float) -> tuple[int, int]:
        return (
            int((x - min_x) / resolution),
            int((y - min_y) / resolution),
        )

    for x1, y1, x2, y2 in walls:
        i0, j0 = cell_of(min(x1, x2) - half, min(y1, y2) - half)
        i1, j1 = cell_of(max(x1, x2) + half, max(y1, y2) + half)
        for j in range(max(0, j0 - 1), min(height, j1 + 2)):
            wy = min_y + (j + 0.5) * resolution
            for i in range(max(0, i0 - 1), min(width, i1 + 2)):
                wx = min_x + (i + 0.5) * resolution
                if _distance_point_segment(wx, wy, x1, y1, x2, y2) <= half:
                    grid[j * width + i] = 0

    # Flood fill from the start cell: only interior reachable space becomes free.
    start_i, start_j = cell_of(sx, sy)
    if grid[start_j * width + start_i] == 0:
        raise SystemExit("start pose is inside a wall; fix the plan")
    stack = [(start_i, start_j)]
    seen = bytearray(width * height)
    seen[start_j * width + start_i] = 1
    grid[start_j * width + start_i] = 254
    while stack:
        i, j = stack.pop()
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ni, nj = i + di, j + dj
            if 0 <= ni < width and 0 <= nj < height:
                index = nj * width + ni
                if not seen[index] and grid[index] != 0:
                    seen[index] = 1
                    grid[index] = 254
                    stack.append((ni, nj))

    # PGM rows go top-down (max y first).
    rows = bytearray()
    for j in range(height - 1, -1, -1):
        rows.extend(grid[j * width : (j + 1) * width])
    header = f"P5\n# generated by plan2world\n{width} {height}\n255\n".encode("ascii")
    return header + bytes(rows), min_x, min_y, width, height


def write_map(plan: dict, to_map, map_pgm: Path, map_yaml: Path) -> dict:
    data, origin_x, origin_y, width, height = rasterize(plan, to_map)
    map_pgm.parent.mkdir(parents=True, exist_ok=True)
    map_pgm.write_bytes(data)
    meta = {
        "image": map_pgm.name,
        "resolution": RESOLUTION,
        "origin": [round(origin_x, 3), round(origin_y, 3), 0.0],
        "negate": 0,
        "occupied_thresh": 0.65,
        "free_thresh": 0.196,
        "mode": "trinary",
    }
    map_yaml.write_text(
        "# generated by tools/plan2world.py\n" + yaml.safe_dump(meta, sort_keys=False),
        encoding="utf-8",
    )
    return {"width": width, "height": height, "origin": (origin_x, origin_y), **meta}


def _alias_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in stripped)
    return " ".join(cleaned.casefold().split())


def wall_segments(plan: dict) -> list[tuple[float, float, float, float]]:
    walls = [tuple(float(v) for v in wall) for wall in plan["walls"]]
    if plan.get("seal_exterior", False):
        # The source plans have window/balcony openings in the exterior wall.
        # A sealed perimeter keeps the 2D occupancy map and the SLAM flood fill
        # inside the apartment. Documented in research/floorplans.json notes.
        xs = [value for wall in walls for value in (wall[0], wall[2])]
        ys = [value for wall in walls for value in (wall[1], wall[3])]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        walls.extend(
            [
                (min_x, min_y, max_x, min_y),
                (max_x, min_y, max_x, max_y),
                (max_x, max_y, min_x, max_y),
                (min_x, max_y, min_x, min_y),
            ]
        )
    return walls


FURNITURE_COLORS = {
    "wood": (0.52, 0.34, 0.20),
    "fabric": (0.36, 0.45, 0.60),
    "white": (0.90, 0.90, 0.88),
    "metal": (0.55, 0.57, 0.60),
    "green": (0.30, 0.55, 0.32),
    "dark": (0.20, 0.22, 0.25),
}


def _room_kind(name: str) -> str:
    for prefix, kind in (
        ("dormitorio", "bedroom"),
        ("sala", "living"),
        ("cocina", "kitchen"),
        ("bano", "bath"),
        ("comedor", "dining"),
        ("oficina", "office"),
        ("pasillo", "hall"),
        ("deposito", "storage"),
        ("patio", "patio"),
        ("entrada", "hall"),
    ):
        if name.startswith(prefix):
            return kind
    return "room"


def _furniture(room: dict) -> list[tuple[float, float, float, float, float, str]]:
    """Visual furniture relative to the room centre: (dx, dy, w, d, h, color)."""
    kind = _room_kind(room["name"])
    w, d = room.get("size", [2.0, 2.0])
    if kind == "bedroom":
        return [
            (0.0, -0.15, min(1.5, w * 0.55), min(2.0, d * 0.55), 0.55, "fabric"),
            (-w / 2 + 0.55, d / 2 - 0.35, 0.9, 0.5, 1.8, "wood"),
        ]
    if kind == "living":
        return [
            (0.0, d / 2 - 0.55, min(1.9, w * 0.55), 0.8, 0.75, "fabric"),
            (0.0, 0.0, 0.9, 0.6, 0.45, "wood"),
            (0.0, -d / 2 + 0.25, 1.2, 0.22, 0.55, "dark"),
        ]
    if kind == "kitchen":
        return [
            (0.0, d / 2 - 0.35, min(1.9, w * 0.75), 0.6, 0.9, "white"),
            (-w / 2 + 0.45, -d / 2 + 0.45, 0.7, 0.7, 1.7, "metal"),
        ]
    if kind == "bath":
        return [
            (-w / 2 + 0.45, -d / 2 + 0.45, 0.42, 0.6, 0.45, "white"),
            (w / 2 - 0.45, d / 2 - 0.35, 0.6, 0.4, 0.8, "white"),
            (w / 2 - 0.55, -d / 2 + 0.55, 0.9, 0.9, 0.06, "metal"),
        ]
    if kind == "dining":
        return [
            (0.0, 0.0, min(1.5, w * 0.55), min(0.95, d * 0.45), 0.75, "wood"),
        ]
    if kind == "office":
        return [
            (0.0, d / 2 - 0.4, min(1.3, w * 0.55), 0.6, 0.75, "wood"),
            (0.0, d / 2 - 0.95, 0.5, 0.5, 0.5, "dark"),
        ]
    if kind == "patio":
        return [(0.0, 0.0, 0.5, 0.5, 0.8, "green")]
    return []


def furniture_placements(plan: dict) -> list[tuple[float, float, float, float, float, str, str]]:
    """World-space furniture exactly as the Gazebo world places it.

    Returns (cx, cy, width, depth, height, color, room_name). The navigation
    map uses the same rectangles, so A* never drives through a bed or a table.
    """
    xs = [value for wall in plan["walls"] for value in (wall[0], wall[2])]
    ys = [value for wall in plan["walls"] for value in (wall[1], wall[3])]
    wx1, wy1, wx2, wy2 = min(xs), min(ys), max(xs), max(ys)
    def overlaps_door(px: float, py: float, fw: float, fd: float) -> bool:
        for door in plan.get("doors", []):
            if abs(float(door["x"]) - px) <= fw / 2.0 + 0.08 and abs(
                float(door["y"]) - py
            ) <= fd / 2.0 + 0.08:
                return True
        return False

    items: list[tuple[float, float, float, float, float, str, str]] = []
    for room in plan["rooms"]:
        rx, ry = room["center"]
        for dx, dy, fw, fd, fh, color_name in _furniture(room):
            px = max(wx1 + 0.25, min(wx2 - 0.25, rx + dx))
            py = max(wy1 + 0.25, min(wy2 - 0.25, ry + dy))
            if overlaps_door(px, py, fw, fd):
                # Never put a bed or wardrobe in front of a door. Mirror it to
                # another corner and keep the first position that clears every
                # opening.
                for cx, cy in (
                    (2.0 * rx - px, py),
                    (px, 2.0 * ry - py),
                    (2.0 * rx - px, 2.0 * ry - py),
                ):
                    cx = max(wx1 + 0.25, min(wx2 - 0.25, cx))
                    cy = max(wy1 + 0.25, min(wy2 - 0.25, cy))
                    if not overlaps_door(cx, cy, fw, fd):
                        px, py = cx, cy
                        break
            items.append((px, py, fw, fd, fh, color_name, room["name"]))
    return items


def write_world(plan: dict, world_path: Path, texture_path: Path | None) -> None:
    x1, y1, x2, y2 = bounds_of(plan, margin=0.4)
    width, depth = x2 - x1, y2 - y1
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    height = float(plan["wall_height_m"])
    thickness = float(plan["wall_thickness_m"])
    lines: list[str] = []
    lines.append('<?xml version="1.0" ?>')
    lines.append('<sdf version="1.9">')
    lines.append(f'  <world name="arv_{plan["slug"]}">')
    for plugin, class_name in (
        ("gz-sim-physics-system", "gz::sim::systems::Physics"),
        ("gz-sim-user-commands-system", "gz::sim::systems::UserCommands"),
        ("gz-sim-scene-broadcaster-system", "gz::sim::systems::SceneBroadcaster"),
        ("gz-sim-sensors-system", "gz::sim::systems::Sensors"),
        ("gz-sim-imu-system", "gz::sim::systems::Imu"),
    ):
        lines.append(f'    <plugin filename="{plugin}" name="{class_name}">')
        if plugin == "gz-sim-sensors-system":
            lines.append("      <render_engine>ogre2</render_engine>")
        lines.append("    </plugin>")
    lines.append('    <physics type="ode">')
    lines.append("      <max_step_size>0.004</max_step_size>")
    lines.append("      <real_time_factor>1.0</real_time_factor>")
    lines.append("    </physics>")
    lines.append("    <scene>")
    lines.append("      <shadows>false</shadows>")
    lines.append("      <ambient>0.35 0.35 0.35 1</ambient>")
    lines.append("      <background>0.68 0.78 0.88 1</background>")
    lines.append("    </scene>")
    lines.append(
        "    <light type=\"directional\" name=\"sun\">"
        "<cast_shadows>false</cast_shadows><pose>0 0 8 0 0 0</pose>"
        "<diffuse>0.72 0.71 0.68 1</diffuse><specular>0.10 0.10 0.10 1</specular>"
        "<direction>-0.4 0.25 -0.9</direction></light>"
    )
    for room in plan["rooms"]:
        rx, ry = room["center"]
        lines.append(
            f'    <light type="point" name="light_{room["name"].replace(" ", "_")}">'
            f"<pose>{rx:.3f} {ry:.3f} {height - 0.2:.3f} 0 0 0</pose>"
            "<diffuse>0.38 0.38 0.36 1</diffuse><specular>0.05 0.05 0.05 1</specular>"
            "<attenuation><range>7</range><constant>0.6</constant><linear>0.15</linear>"
            "<quadratic>0.03</quadratic></attenuation></light>"
        )
    lines.append('    <model name="floor">')
    lines.append("      <static>true</static>")
    lines.append('      <pose>' f"{cx:.3f} {cy:.3f} -0.05 0 0 0" "</pose>")
    lines.append('      <link name="floor_link">')
    lines.append('        <collision name="floor_collision"><geometry><box><size>'
                 f"{width + 4:.3f} {depth + 4:.3f} 0.1</size></box></geometry></collision>")
    lines.append(
        '        <visual name="floor_visual"><geometry><box><size>'
        f"{width + 4:.3f} {depth + 4:.3f} 0.1</size></box></geometry>"
        "<material><ambient>0.62 0.60 0.56 1</ambient><diffuse>0.70 0.68 0.63 1</diffuse></material>"
        "</visual>"
    )
    lines.append("      </link>")
    lines.append("    </model>")

    lines.append('    <model name="room_floors">')
    lines.append("      <static>true</static>")
    lines.append('      <link name="rooms_link">')
    wall_xs = [value for wall in plan["walls"] for value in (wall[0], wall[2])]
    wall_ys = [value for wall in plan["walls"] for value in (wall[1], wall[3])]
    wx1, wy1, wx2, wy2 = min(wall_xs), min(wall_ys), max(wall_xs), max(wall_ys)
    for index, room in enumerate(plan["rooms"]):
        rx, ry = room["center"]
        rw, rh = room.get("size", [1.0, 1.0])
        # Room polygons are irregular; the plan only carries axis-aligned
        # bounding boxes. Clip them to the perimeter so the floor colour does
        # not bleed outside the house.
        rx1 = max(wx1 + 0.16, rx - rw / 2)
        rx2 = min(wx2 - 0.16, rx + rw / 2)
        ry1 = max(wy1 + 0.16, ry - rh / 2)
        ry2 = min(wy2 - 0.16, ry + rh / 2)
        rw, rh = max(0.2, rx2 - rx1), max(0.2, ry2 - ry1)
        rx, ry = (rx1 + rx2) / 2, (ry1 + ry2) / 2
        color = ROOM_COLORS[index % len(ROOM_COLORS)]
        lines.append(
            f'        <visual name="room_floor_{index}"><pose>{rx:.3f} {ry:.3f} 0.003 0 0 0</pose>'
            f"<geometry><box><size>{rw:.3f} {rh:.3f} 0.004</size></box></geometry>"
            f"<material><ambient>{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} 1</ambient>"
            f"<diffuse>{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} 1</diffuse></material></visual>"
        )
    lines.append("      </link>")
    lines.append("    </model>")

    lines.append('    <model name="house_walls">')
    lines.append("      <static>true</static>")
    lines.append('      <link name="walls_link">')
    for index, (ax, ay, bx, by) in enumerate(plan["walls"]):
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-3:
            continue
        yaw = math.atan2(by - ay, bx - ax)
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        lines.append(
            f'        <collision name="wall_{index}"><pose>{mx:.3f} {my:.3f} {height / 2:.3f} 0 0 {yaw:.6f}</pose>'
            f"<geometry><box><size>{length:.3f} {thickness:.3f} {height:.3f}</size></box></geometry></collision>"
        )
        lines.append(
            f'        <visual name="wall_visual_{index}"><pose>{mx:.3f} {my:.3f} {height / 2:.3f} 0 0 {yaw:.6f}</pose>'
            f"<geometry><box><size>{length:.3f} {thickness:.3f} {height:.3f}</size></box></geometry>"
            "<material><ambient>0.82 0.82 0.80 1</ambient><diffuse>0.88 0.88 0.86 1</diffuse>"
            "<specular>0.05 0.05 0.05 1</specular></material></visual>"
        )
    lines.append("      </link>")
    lines.append("    </model>")
    # A low railing follows the footprint. Unlike the old full-height sealed
    # rectangle, it reads as a terrace edge, not a second wall.
    lines.append('    <model name="railing">')
    lines.append("      <static>true</static>")
    lines.append('      <link name="railing_link">')
    rail_h = 0.35
    rail_t = 0.08
    for index, (ax, ay, bx, by) in enumerate((
        (wx1, wy1, wx2, wy1),
        (wx2, wy1, wx2, wy2),
        (wx2, wy2, wx1, wy2),
        (wx1, wy2, wx1, wy1),
    )):
        length = math.hypot(bx - ax, by - ay)
        yaw = math.atan2(by - ay, bx - ax)
        mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
        lines.append(
            f'        <collision name="rail_collision_{index}"><pose>{mx:.3f} {my:.3f} {rail_h/2:.3f} 0 0 {yaw:.6f}</pose>'
            f"<geometry><box><size>{length:.3f} {rail_t:.3f} {rail_h:.3f}</size></box></geometry></collision>"
        )
        lines.append(
            f'        <visual name="rail_visual_{index}"><pose>{mx:.3f} {my:.3f} {rail_h/2:.3f} 0 0 {yaw:.6f}</pose>'
            f"<geometry><box><size>{length:.3f} {rail_t:.3f} {rail_h:.3f}</size></box></geometry>"
            "<material><ambient>0.30 0.32 0.35 1</ambient><diffuse>0.36 0.38 0.42 1</diffuse></material></visual>"
        )
    lines.append("      </link>")
    lines.append("    </model>")

    # Door frames: two posts and a lintel at every declared opening.
    lines.append('    <model name="door_frames">')
    lines.append("      <static>true</static>")
    lines.append('      <link name="frames_link">')
    frame_index = 0
    for door in plan.get("doors", []):
        wall_index = int(door.get("wall_index", -1))
        if not (0 <= wall_index < len(plan["walls"])):
            continue
        ax, ay, bx, by = plan["walls"][wall_index]
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-3:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        half = float(door.get("width_m", 0.85)) / 2.0
        cx_, cy_ = float(door["x"]), float(door["y"])
        yaw = math.atan2(uy, ux)
        for side in (-1.0, 1.0):
            px, py = cx_ + side * half * ux, cy_ + side * half * uy
            lines.append(
                f'        <visual name="frame_post_{frame_index}_{side:+.0f}"><pose>{px:.3f} {py:.3f} 1.05 0 0 {yaw:.6f}</pose>'
                f"<geometry><box><size>0.08 {thickness + 0.02:.3f} 2.1</size></box></geometry>"
                "<material><ambient>0.55 0.36 0.20 1</ambient><diffuse>0.62 0.42 0.24 1</diffuse></material></visual>"
            )
        lines.append(
            f'        <visual name="frame_lintel_{frame_index}"><pose>{cx_:.3f} {cy_:.3f} 2.05 0 0 {yaw:.6f}</pose>'
            f"<geometry><box><size>{half*2:.3f} {thickness + 0.02:.3f} 0.10</size></box></geometry>"
            "<material><ambient>0.55 0.36 0.20 1</ambient><diffuse>0.62 0.42 0.24 1</diffuse></material></visual>"
        )
        frame_index += 1
    lines.append("      </link>")
    lines.append("    </model>")

    # Windows on the exterior side nearest each room. Visual only.
    lines.append('    <model name="windows">')
    lines.append("      <static>true</static>")
    lines.append('      <link name="windows_link">')
    for index, room in enumerate(plan["rooms"]):
        rx, ry = room["center"]
        distances = {
            "left": abs(rx - wx1), "right": abs(wx2 - rx),
            "bottom": abs(ry - wy1), "top": abs(wy2 - ry),
        }
        side = min(distances, key=distances.get)
        if distances[side] > 1.0:
            continue
        if side in ("left", "right"):
            px = wx1 if side == "left" else wx2
            length = min(1.2, room.get("size", [1.2, 1.2])[1] * 0.5)
            pose = f"{px:.3f} {ry:.3f} 1.45 0 0 1.5708"
            size = f"0.05 {length:.3f} 1.2"
        else:
            py = wy1 if side == "bottom" else wy2
            length = min(1.2, room.get("size", [1.2, 1.2])[0] * 0.5)
            pose = f"{rx:.3f} {py:.3f} 1.45 0 0 0"
            size = f"{length:.3f} 0.05 1.2"
        lines.append(
            f'        <visual name="window_{index}"><pose>{pose}</pose>'
            f"<geometry><box><size>{size}</size></box></geometry>"
            "<material><ambient>0.55 0.78 0.95 1</ambient><diffuse>0.60 0.82 0.98 1</diffuse></material></visual>"
        )
    lines.append("      </link>")
    lines.append("    </model>")

    # Visual furniture. It has no collision so Nav2's wall-only map remains
    # valid; the goal is a readable house, not a physics showcase.
    lines.append('    <model name="furniture">')
    lines.append("      <static>true</static>")
    lines.append('      <link name="furniture_link">')
    furniture_index = 0
    for px, py, fw, fd, fh, color_name, _room in furniture_placements(plan):
        color = FURNITURE_COLORS[color_name]
        lines.append(
            f'        <visual name="furniture_{furniture_index}"><pose>{px:.3f} {py:.3f} {fh/2:.3f} 0 0 0</pose>'
            f"<geometry><box><size>{fw:.3f} {fd:.3f} {fh:.3f}</size></box></geometry>"
            f"<material><ambient>{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} 1</ambient>"
            f"<diffuse>{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} 1</diffuse></material></visual>"
        )
        furniture_index += 1
    lines.append("      </link>")
    lines.append("    </model>")

    lines.append("    <gui fullscreen=\"false\">")
    lines.append("      <camera name=\"user_camera\">")
    lines.append(
        f"        <pose>{cx:.2f} {cy:.2f} {max(width, depth) * 1.1:.2f} 0 1.2 0</pose>"
        "<view_controller>orbit</view_controller></camera>"
    )
    lines.append("    </gui>")
    lines.append("  </world>")
    lines.append("</sdf>")
    world_path.parent.mkdir(parents=True, exist_ok=True)
    world_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_site(plan: dict, to_map, yaw_to_map, site_path: Path, map_rel: str) -> dict:
    sx, sy = to_map(plan["start"][0], plan["start"][1])
    start_yaw = yaw_to_map(plan["start"][2] if len(plan["start"]) > 2 else 0.0)
    waypoints: dict[str, dict] = {
        "home": {
            "pose": [0.0, 0.0, 0.0],
            "tolerance": {"xy": 0.20, "yaw": 0.30},
            "aliases": ["home", "inicio", "origen", "base", "casa", "punto inicial"],
        }
    }
    used_aliases = {_alias_key(alias) for alias in waypoints["home"]["aliases"]}
    used_aliases.add(_alias_key("home"))
    for room in plan["rooms"]:
        pose_world = room.get("pose") or [room["center"][0], room["center"][1], 0.0]
        mx, my = to_map(pose_world[0], pose_world[1])
        yaw = yaw_to_map(pose_world[2] if len(pose_world) > 2 else 0.0)
        name = room["name"]
        if name == "home":
            continue
        aliases = []
        for alias in [name, *room.get("aliases", [])]:
            key = _alias_key(alias)
            if key and key not in used_aliases:
                used_aliases.add(key)
                aliases.append(str(alias))
        waypoints[name] = {
            "pose": [round(mx, 3), round(my, 3), round(yaw, 3)],
            "tolerance": {"xy": float(room.get("tolerance_xy", 0.25)), "yaw": 0.35},
            "aliases": aliases,
        }
    site = {
        "name": plan["slug"],
        "description": plan.get("title", plan["slug"]),
        "map": map_rel,
        "frame": "map",
        "source_url": plan.get("source_url", ""),
        "license": plan.get("license", ""),
        "start_world": [round(float(v), 3) for v in plan["start"]],
        "start_map": [round(sx, 3), round(sy, 3), round(start_yaw, 3)],
        "waypoints": waypoints,
    }
    site_path.parent.mkdir(parents=True, exist_ok=True)
    site_path.write_text(
        "# generated by tools/plan2world.py\n"
        + yaml.safe_dump(site, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return site


def write_preview(plan: dict, preview_path: Path, texture_path: Path | None) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.patches as patches
    except Exception:  # noqa: BLE001
        return False

    x1, y1, x2, y2 = bounds_of(plan, margin=0.3)
    fig_w = max(4.0, (x2 - x1) * 0.9)
    fig_h = max(3.0, (y2 - y1) * 0.9)
    for texture in (False, True):
        fig = plt.figure(figsize=(fig_w, fig_h), dpi=120)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set_xlim(x1, x2)
        ax.set_ylim(y1, y2)
        ax.set_aspect("equal")
        ax.axis("off")
        ax.add_patch(patches.Rectangle((x1, y1), x2 - x1, y2 - y1, facecolor="#f4f1ea" if not texture else "#efece4"))
        for index, room in enumerate(plan["rooms"]):
            cx, cy = room["center"]
            w, h = room.get("size", [1, 1])
            color = ROOM_COLORS[index % len(ROOM_COLORS)]
            ax.add_patch(
                patches.Rectangle(
                    (cx - w / 2, cy - h / 2), w, h,
                    facecolor=color,
                    edgecolor="none",
                    linewidth=0.5,
                )
            )
            ax.text(cx, cy, room["name"].replace("_", " "), ha="center", va="center",
                    fontsize=10 if not texture else 8, color="#333333",
                    family="DejaVu Sans", fontweight="bold" if not texture else "normal")
        for ax_, ay_, bx_, by_ in wall_segments(plan):
            ax.plot([ax_, bx_], [ay_, by_], color="#2b2b2b" if not texture else "#4a4a4a",
                    linewidth=4.0 if not texture else 3.0, solid_capstyle="round")
        if not texture:
            sx, sy = plan["start"][0], plan["start"][1]
            yaw = plan["start"][2] if len(plan["start"]) > 2 else 0.0
            ax.annotate("", xy=(sx + 0.6 * math.cos(yaw), sy + 0.6 * math.sin(yaw)),
                        xytext=(sx, sy), arrowprops=dict(arrowstyle="->", color="#c0392b", lw=2))
            ax.plot([sx], [sy], "o", color="#c0392b", markersize=5)
            fig.text(
                0.5,
                0.985,
                f"{plan.get('title', plan['slug'])}  ·  {x2 - x1:.1f} × {y2 - y1:.1f} m  ·  "
                f"{len(plan['rooms'])} rooms",
                ha="center",
                va="top",
                fontsize=9,
                color="#333333",
            )
        if texture and texture_path is not None:
            texture_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(texture_path, dpi=110)
        elif not texture:
            preview_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(preview_path, dpi=120)
        plt.close(fig)
    return True


def generate(plan_path: Path) -> dict:
    plan = load_plan(plan_path)
    slug = plan["slug"]
    to_map, yaw_to_map = transform_factory(plan["start"])

    world_path = ROOT / "src" / "arv_bringup" / "worlds" / f"{slug}.sdf"
    texture_path = ROOT / "src" / "arv_bringup" / "materials" / f"{slug}.png"
    map_pgm = ROOT / "maps" / f"{slug}_gt.pgm"
    map_yaml = ROOT / "maps" / f"{slug}_gt.yaml"
    site_path = ROOT / "sites" / f"site_{slug}.yaml"
    preview_path = ROOT / "docs" / "maps" / f"{slug}.png"

    write_world(plan, world_path, texture_path)
    meta = write_map(plan, to_map, map_pgm, map_yaml)
    site = write_site(plan, to_map, yaw_to_map, site_path, f"../maps/{slug}.yaml")
    rendered = write_preview(plan, preview_path, texture_path)
    return {
        "slug": slug,
        "plan": str(plan_path),
        "world": str(world_path),
        "map": str(map_yaml),
        "site": str(site_path),
        "preview": str(preview_path) if rendered else None,
        "waypoints": list(site["waypoints"]),
        "grid": f"{meta['width']}x{meta['height']} @ {RESOLUTION} m",
        "size_m": [round(bounds_of(plan)[2] - bounds_of(plan)[0], 2),
                   round(bounds_of(plan)[3] - bounds_of(plan)[1], 2)],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plans", nargs="+", help="plan JSON file(s)")
    parser.add_argument("--json", action="store_true", help="print a JSON summary")
    args = parser.parse_args()
    results = []
    for raw in args.plans:
        result = generate(Path(raw))
        results.append(result)
        if not args.json:
            print(
                f"{result['slug']}: {result['size_m'][0]}x{result['size_m'][1]} m, "
                f"{len(result['waypoints'])} named places, grid {result['grid']}"
            )
            print(f"  world  {result['world']}")
            print(f"  map    {result['map']}")
            print(f"  site   {result['site']}")
            print(f"  image  {result['preview']}")
    if args.json:
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
