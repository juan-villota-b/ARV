#!/usr/bin/env python3
"""Small map utilities: validate ROS maps and render them for review."""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import yaml


def read_pgm(path: Path) -> tuple[int, int, bytes]:
    data = path.read_bytes()
    if not data.startswith(b"P5"):
        raise SystemExit(f"{path} is not a binary PGM (P5)")
    index = 2
    tokens: list[bytes] = []
    while len(tokens) < 3:
        while index < len(data) and data[index : index + 1].isspace():
            index += 1
        if data[index : index + 1] == b"#":
            while index < len(data) and data[index : index + 1] != b"\n":
                index += 1
            continue
        start = index
        while index < len(data) and not data[index : index + 1].isspace():
            index += 1
        tokens.append(data[start:index])
    index += 1
    width, height, maxval = (int(token) for token in tokens)
    if maxval != 255:
        raise SystemExit(f"{path}: unsupported maxval {maxval}")
    pixels = data[index : index + width * height]
    if len(pixels) != width * height:
        raise SystemExit(f"{path}: truncated PGM")
    return width, height, pixels


def validate(map_yaml: Path) -> dict:
    meta = yaml.safe_load(map_yaml.read_text(encoding="utf-8"))
    image = map_yaml.parent / meta["image"]
    width, height, pixels = read_pgm(image)
    occupied = sum(1 for value in pixels if value == 0)
    free = sum(1 for value in pixels if value >= 250)
    unknown = sum(1 for value in pixels if 200 <= value < 250)
    origin = meta.get("origin", [0, 0, 0])
    return {
        "yaml": str(map_yaml),
        "image": str(image),
        "resolution": meta["resolution"],
        "width": width,
        "height": height,
        "size_m": [round(width * meta["resolution"], 2), round(height * meta["resolution"], 2)],
        "origin": origin,
        "occupied": occupied,
        "free": free,
        "unknown": unknown,
        "free_ratio": round(free / (width * height), 4),
        "ok": occupied > 100 and free > 1000,
    }


def render(map_yaml: Path, output: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    meta = yaml.safe_load(map_yaml.read_text(encoding="utf-8"))
    width, height, pixels = read_pgm(map_yaml.parent / meta["image"])
    resolution = float(meta["resolution"])
    ox, oy = meta["origin"][0], meta["origin"][1]
    grid = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width)
    fig, ax = plt.subplots(figsize=(8, 8 * height / max(width, 1)), dpi=110)
    ax.imshow(
        np.flipud(grid),
        cmap="gray",
        vmin=0,
        vmax=255,
        extent=(ox, ox + width * resolution, oy, oy + height * resolution),
        origin="lower",
    )
    ax.set_aspect("equal")
    ax.set_xlabel("x [m]")
    ax.set_ylabel("y [m]")
    ax.set_title(
        f"{map_yaml.stem}  ·  {width}x{height} @ {resolution} m  ·  "
        f"{width * resolution:.1f} × {height * resolution:.1f} m"
    )
    ax.grid(True, alpha=0.2)
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(output)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("map_yaml", help="ROS map YAML")
    parser.add_argument("--render", help="write a PNG preview here")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    path = Path(args.map_yaml)
    info = validate(path)
    if args.render:
        render(path, Path(args.render))
        info["render"] = args.render
    if args.json:
        import json

        print(json.dumps(info, indent=2))
    else:
        print(
            f"{path}: {info['width']}x{info['height']} ({info['size_m'][0]}x{info['size_m'][1]} m), "
            f"occupied={info['occupied']} free={info['free']} unknown={info['unknown']}, "
            f"ok={info['ok']}"
        )
    if not info["ok"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
