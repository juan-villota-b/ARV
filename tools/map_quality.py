#!/usr/bin/env python3
"""Check whether an occupancy map's walls are aligned with the map axes.

A SLAM map built while the robot was rotating can be coherent but rotated
relative to the site frame; AMCL would then start with the wrong orientation.
The structure tensor of the occupied pixels gives the dominant wall direction
modulo 90 degrees. Aligned maps are within a few degrees of the axes.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import yaml


def read_pgm(path: Path) -> tuple[int, int, np.ndarray]:
    raw = path.read_bytes()
    if not raw.startswith(b"P5"):
        raise SystemExit(f"{path} is not a binary PGM")
    tokens: list[bytes] = []
    index = 2
    while len(tokens) < 3:
        while index < len(raw) and raw[index : index + 1].isspace():
            index += 1
        if raw[index : index + 1] == b"#":
            while index < len(raw) and raw[index : index + 1] != b"\n":
                index += 1
            continue
        start = index
        while index < len(raw) and not raw[index : index + 1].isspace():
            index += 1
        tokens.append(raw[start:index])
    index += 1
    width, height, _maxval = (int(token) for token in tokens)
    data = np.frombuffer(raw[index : index + width * height], dtype=np.uint8)
    return width, height, data.reshape(height, width)


def wall_angle(map_yaml: Path) -> dict:
    meta = yaml.safe_load(map_yaml.read_text(encoding="utf-8"))
    image = map_yaml.parent / meta["image"]
    _width, _height, grid = read_pgm(image)
    occupied = (grid < 80).astype(np.float64)
    # Gradients of the binary wall image. Interior only.
    gx = np.zeros_like(occupied)
    gy = np.zeros_like(occupied)
    gx[:, 1:-1] = occupied[:, 2:] - occupied[:, :-2]
    gy[1:-1, :] = occupied[2:, :] - occupied[:-2, :]
    mask = occupied > 0.5
    if mask.sum() < 50:
        return {"ok": False, "reason": "not enough occupied pixels", "aligned": False}
    jxx = float((gx[mask] ** 2).sum())
    jyy = float((gy[mask] ** 2).sum())
    jxy = float((gx[mask] * gy[mask]).sum())
    theta = 0.5 * math.atan2(2.0 * jxy, jxx - jyy)  # gradient direction
    wall_angle_deg = (math.degrees(theta) + 90.0) % 90.0
    deviation = min(wall_angle_deg, 90.0 - wall_angle_deg)
    return {
        "ok": True,
        "map": str(map_yaml),
        "occupied_pixels": int(mask.sum()),
        "wall_angle_deg": round(wall_angle_deg, 2),
        "deviation_deg": round(deviation, 2),
        "aligned": deviation <= 8.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map_yaml")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--max-deviation", type=float, default=8.0)
    args = parser.parse_args()
    info = wall_angle(Path(args.map_yaml))
    info["aligned"] = bool(info.get("aligned")) and info.get("deviation_deg", 999) <= args.max_deviation
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(
            f"{args.map_yaml}: wall angle {info.get('wall_angle_deg')} deg, "
            f"deviation {info.get('deviation_deg')} deg, aligned={info['aligned']}"
        )
    raise SystemExit(0 if info["aligned"] else 1)


if __name__ == "__main__":
    main()
