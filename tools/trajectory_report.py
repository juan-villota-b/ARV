#!/usr/bin/env python3
"""Plan the room-by-room trajectory of every site and write a JSON report.

The report is the machine-readable record of what the robot would drive for a
patrol through every named room: leg, number of points, length and minimum wall
clearance measured on the continuous polyline. It uses the same A* parameters
as the task manager, so a regression in the route planner shows up here too.

Usage:
  tools/trajectory_report.py                    # writes docs/evidence/trajectories.json
  tools/trajectory_report.py --json             # prints it
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))

from arv_core.grid_planner import GridMap, plan_route  # noqa: E402
from arv_core.site import Site  # noqa: E402

CLEARANCE_CELLS = 5
SPACING_M = 0.20
SOFT_CLEARANCE_CELLS = 8.0
SOFT_COST_WEIGHT = 2.0
MIN_CLEARANCE_M = 0.18


def house_report(site_path: Path) -> dict:
    site = Site.load(site_path)
    map_path = site.map_path()
    if map_path is None or not map_path.exists():
        raise SystemExit(f"{site_path}: map not found")
    grid = GridMap.load(map_path)
    home = site.home()
    if home is None:
        raise SystemExit(f"{site_path}: no home waypoint")

    order = [wp for name, wp in site.waypoints.items() if name != home.name]
    stops = [home, *order, home]
    legs = []
    for start, goal in zip(stops, stops[1:]):
        route = plan_route(
            grid,
            (start.x, start.y),
            (goal.x, goal.y),
            clearance_cells=CLEARANCE_CELLS,
            spacing=SPACING_M,
            soft_clearance_cells=SOFT_CLEARANCE_CELLS,
            soft_cost_weight=SOFT_COST_WEIGHT,
            min_clearance_m=MIN_CLEARANCE_M,
        )
        if route is None:
            legs.append(
                {
                    "from": start.name,
                    "to": goal.name,
                    "route": None,
                    "error": "no A* route",
                }
            )
            continue
        legs.append(
            {
                "from": start.name,
                "to": goal.name,
                "points": len(route.points),
                "length_m": round(route.length(), 3),
                "min_clearance_m": round(route.min_clearance_m, 3),
                "start": [round(v, 3) for v in route.start],
                "goal": [round(v, 3) for v in route.goal],
                "goal_adjusted": route.goal_adjusted,
            }
        )
    return {
        "site": str(site_path.resolve().relative_to(ROOT)),
        "map": str(map_path.resolve().relative_to(ROOT)),
        "resolution_m": grid.resolution,
        "home": [round(home.x, 3), round(home.y, 3), round(home.yaw, 3)],
        "legs": legs,
        "total_length_m": round(sum(leg.get("length_m", 0.0) for leg in legs), 3),
        "min_clearance_m": round(
            min((leg.get("min_clearance_m", 0.0) for leg in legs), default=0.0), 3
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the report")
    parser.add_argument(
        "--output",
        default=str(ROOT / "docs" / "evidence" / "trajectories.json"),
        help="output JSON path",
    )
    args = parser.parse_args()

    houses = {}
    for plan_path in sorted((ROOT / "maps" / "plans").glob("*.json")):
        slug = plan_path.stem
        site_path = ROOT / "sites" / f"site_{slug}.yaml"
        if site_path.exists():
            houses[slug] = house_report(site_path)
    report = {
        "generated_by": "tools/trajectory_report.py",
        "route_parameters": {
            "clearance_cells": CLEARANCE_CELLS,
            "spacing_m": SPACING_M,
            "soft_clearance_cells": SOFT_CLEARANCE_CELLS,
            "soft_cost_weight": SOFT_COST_WEIGHT,
            "min_clearance_m": MIN_CLEARANCE_M,
        },
        "houses": houses,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"wrote {output}")
        for slug, data in houses.items():
            print(
                f"{slug}: {len(data['legs'])} legs, {data['total_length_m']:.2f} m, "
                f"min clearance {data['min_clearance_m']:.2f} m"
            )


if __name__ == "__main__":
    main()
