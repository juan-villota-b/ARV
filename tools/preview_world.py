#!/usr/bin/env python3
"""Inject an isometric preview camera into a generated ARV world.

Usage:
  tools/preview_world.py src/arv_bringup/worlds/<house>.sdf /tmp/opencode/arv/preview_<house>.sdf
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import yaml


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    source = Path(sys.argv[1])
    target = Path(sys.argv[2])
    text = source.read_text(encoding="utf-8")

    # Center and size from the floor-plan bounds, not from the mesh.
    plan_path = Path(__file__).resolve().parents[1] / "maps" / "plans" / f"{source.stem}.json"
    if plan_path.exists():
        import json

        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        xs = [value for wall in plan["walls"] for value in (wall[0], wall[2])]
        ys = [value for wall in plan["walls"] for value in (wall[1], wall[3])]
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        width = max(xs) - min(xs)
        depth = max(ys) - min(ys)
    else:
        cx = cy = 5.0
        width = depth = 10.0

    size = max(width, depth)
    height = 1.15 * size + 4.0
    px = cx - 0.95 * size
    py = cy - 1.05 * size
    horizontal = math.hypot(cx - px, cy - py)
    yaw = math.atan2(cy - py, cx - px)
    pitch = math.atan2(height, horizontal)
    camera = f"""
    <model name="preview_camera">
      <static>true</static>
      <pose>{px:.3f} {py:.3f} {height:.3f} 0 {pitch:.4f} {yaw:.4f}</pose>
      <link name="camera_link">
        <sensor name="preview" type="camera">
          <topic>preview</topic>
          <always_on>true</always_on>
          <update_rate>2</update_rate>
          <camera>
            <horizontal_fov>1.15</horizontal_fov>
            <image><width>1280</width><height>800</height><format>R8G8B8</format></image>
            <clip><near>0.1</near><far>200</far></clip>
          </camera>
          <visualize>false</visualize>
        </sensor>
      </link>
    </model>
"""
    text = text.replace("  </world>", camera + "  </world>")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"{target} (camera at {cx:.1f},{cy:.1f} z={height:.1f})")


if __name__ == "__main__":
    main()
