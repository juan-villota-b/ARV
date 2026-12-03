#!/usr/bin/env python3
"""Measure how much of a reference house the explored SLAM map actually saw.

The explored map comes from ``map_saver`` after the frontier run; the reference
map is the generated ground-truth plan (``maps/<house>_gt.yaml``). Both use the
same origin convention (the robot start pose), so the report translates cell
indices by the difference of the two YAML origins and counts how many free
reference cells are known in the explored map. It also reports per-room
coverage from the plan rectangles.

Usage:
  tools/exploration_report.py --explored maps/casa_explored.yaml \
      --reference maps/casa_gt.yaml --plan maps/plans/casa.json \
      --trajectory /tmp/trajectory.jsonl \
      --output docs/evidence/exploration.json \
      --markdown docs/evidence/exploration.md
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))
sys.path.insert(0, str(ROOT / "src" / "arv_core"))

from arv_explore.frontier import FREE, OCCUPIED, UNKNOWN, Grid  # noqa: E402


def coverage(
    explored: Grid,
    reference: Grid,
    *,
    room_rectangles: list[tuple[str, float, float, float, float]] | None = None,
    plan_start: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict:
    """Cell-level coverage with the reference origin mapped onto the explored one."""
    if abs(explored.resolution - reference.resolution) > 1e-9:
        raise ValueError("maps have different resolutions")
    dx = int(round((reference.origin_x - explored.origin_x) / reference.resolution))
    dy = int(round((reference.origin_y - explored.origin_y) / reference.resolution))

    totals = {"free_cells": 0, "known": 0, "free": 0, "occupied": 0, "unknown": 0, "outside": 0}
    for j in range(reference.height):
        for i in range(reference.width):
            if reference.get(i, j) != FREE:
                continue
            totals["free_cells"] += 1
            ei, ej = i + dx, j + dy
            if not explored.in_bounds(ei, ej):
                totals["outside"] += 1
            elif explored.get(ei, ej) == FREE:
                totals["known"] += 1
                totals["free"] += 1
            elif explored.get(ei, ej) == OCCUPIED:
                totals["known"] += 1
                totals["occupied"] += 1
            else:
                totals["unknown"] += 1
    total = max(1, totals["free_cells"])
    summary = {
        "free_cells_reference": totals["free_cells"],
        "known_fraction": round(totals["known"] / total, 4),
        "free_fraction": round(totals["free"] / total, 4),
        "occupied_fraction": round(totals["occupied"] / total, 4),
        "unknown_fraction": round(totals["unknown"] / total, 4),
        "outside_fraction": round(totals["outside"] / total, 4),
        "offset_cells": [dx, dy],
    }

    rooms = []
    start_x, start_y, start_yaw = plan_start
    cos_yaw, sin_yaw = math.cos(-start_yaw), math.sin(-start_yaw)
    for name, wx, wy, width, depth in room_rectangles or []:
        # The plan stores world coordinates; the map origin is the robot start
        # pose and the map frame is rotated by -start_yaw (PLAN.md section 5).
        world_dx, world_dy = wx - start_x, wy - start_y
        cx = cos_yaw * world_dx - sin_yaw * world_dy
        cy = sin_yaw * world_dx + cos_yaw * world_dy
        i0, j0 = reference.world_to_cell(cx - width / 2.0, cy - depth / 2.0)
        i1, j1 = reference.world_to_cell(cx + width / 2.0, cy + depth / 2.0)
        free = known = 0
        for j in range(max(0, j0), min(reference.height, j1 + 1)):
            for i in range(max(0, i0), min(reference.width, i1 + 1)):
                if reference.get(i, j) != FREE:
                    continue
                free += 1
                ei, ej = i + dx, j + dy
                if explored.in_bounds(ei, ej) and explored.get(ei, ej) != UNKNOWN:
                    known += 1
        rooms.append(
            {
                "name": name,
                "free_cells": free,
                "known_fraction": round(known / max(1, free), 4),
            }
        )
    summary["rooms"] = rooms
    summary["min_room_coverage"] = round(
        min((room["known_fraction"] for room in rooms), default=0.0), 4
    )
    return summary


def trajectory_summary(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {}
    points = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
            points.append((float(entry["x"]), float(entry["y"])))
        except (ValueError, KeyError, TypeError):
            continue
    if not points:
        return {"points": 0}
    length = sum(
        ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        for a, b in zip(points, points[1:])
    )
    return {
        "points": len(points),
        "length_m": round(length, 2),
        "start": [round(points[0][0], 2), round(points[0][1], 2)],
        "end": [round(points[-1][0], 2), round(points[-1][1], 2)],
    }


def markdown(report: dict) -> str:
    summary = report["coverage"]
    lines = [
        f"# Exploración — {report['house']}",
        "",
        f"Mapa explorado: `{report['explored_map']}`  ",
        f"Referencia: `{report['reference_map']}`  ",
        f"Desfase de origen: {summary['offset_cells']} celdas",
        "",
        "| Métrica | Valor |",
        "|---|---|",
        f"| Celdas libres de referencia | {summary['free_cells_reference']} |",
        f"| Cobertura conocida | {summary['known_fraction'] * 100:.1f} % |",
        f"| Libres observadas | {summary['free_fraction'] * 100:.1f} % |",
        f"| Ocupadas observadas | {summary['occupied_fraction'] * 100:.1f} % |",
        f"| Desconocidas | {summary['unknown_fraction'] * 100:.1f} % |",
        f"| Fuera del mapa SLAM | {summary['outside_fraction'] * 100:.1f} % |",
        f"| Cobertura mínima por cuarto | {summary['min_room_coverage'] * 100:.1f} % |",
        "",
    ]
    if summary.get("rooms"):
        lines += ["| Cuarto | Libres | Cobertura |", "|---|---|---|"]
        for room in summary["rooms"]:
            lines.append(
                f"| {room['name']} | {room['free_cells']} | {room['known_fraction'] * 100:.1f} % |"
            )
        lines.append("")
    if report.get("trajectory"):
        trajectory = report["trajectory"]
        lines += [
            f"Trayectoria: {trajectory.get('points', 0)} muestras, "
            f"{trajectory.get('length_m', 0.0)} m.",
            "",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--explored", required=True)
    parser.add_argument("--reference", default="")
    parser.add_argument("--plan", default="")
    parser.add_argument("--trajectory", default="")
    parser.add_argument("--output", default="")
    parser.add_argument("--markdown", default="")
    args = parser.parse_args(argv)

    explored = Grid.from_yaml(args.explored)
    report: dict = {
        "house": Path(args.explored).stem.removesuffix("_explored").removesuffix("_gt"),
        "explored_map": str(Path(args.explored)),
        "reference_map": args.reference,
        "explored_stats": {
            "known_free_m2": round(explored.known_free_cells() * explored.resolution**2, 2),
            "unknown_cells": explored.unknown_cells(),
        },
    }
    if args.reference:
        reference = Grid.from_yaml(args.reference)
        rectangles = None
        plan_start = (0.0, 0.0, 0.0)
        if args.plan:
            plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
            plan_start = tuple(float(value) for value in plan.get("start", [0, 0, 0]))
            rectangles = [
                (
                    str(room.get("display_name") or room.get("name")),
                    float(room["center"][0]),
                    float(room["center"][1]),
                    float(room["size"][0]),
                    float(room["size"][1]),
                )
                for room in plan.get("rooms", [])
            ]
        report["coverage"] = coverage(
            explored,
            reference,
            room_rectangles=rectangles,
            plan_start=plan_start,  # type: ignore[arg-type]
        )
    report["trajectory"] = trajectory_summary(
        Path(args.trajectory) if args.trajectory else None
    )

    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.markdown:
        output = Path(args.markdown)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(markdown(report) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
