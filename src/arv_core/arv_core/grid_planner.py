"""Occupancy-grid A* used by the deterministic routes.

Pure Python (no ROS), so it is unit-testable. Grid values follow the ROS map
convention: 0 = occupied, 254 = free, 205 = unknown.

Two entry points:

* :func:`astar` — world points from start to goal, no resampling.
* :func:`plan_route` — the executor-friendly wrapper: snaps start and goal to
  clear cells, runs A* and resamples the path for a waypoint follower.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass
class GridMap:
    width: int
    height: int
    resolution: float
    origin_x: float
    origin_y: float
    data: bytes

    @classmethod
    def load(cls, yaml_path: str | Path) -> "GridMap":
        yaml_path = Path(yaml_path)
        meta = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        image = yaml_path.parent / meta["image"]
        raw = image.read_bytes()
        if not raw.startswith(b"P5"):
            raise ValueError(f"{image} is not a binary PGM")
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
        pixels = raw[index : index + width * height]
        if len(pixels) != width * height:
            raise ValueError(f"{image} is truncated")
        origin = meta.get("origin", [0.0, 0.0, 0.0])
        return cls(
            width=width,
            height=height,
            resolution=float(meta["resolution"]),
            origin_x=float(origin[0]),
            origin_y=float(origin[1]),
            data=pixels,
        )

    def is_free(self, i: int, j: int) -> bool:
        if not (0 <= i < self.width and 0 <= j < self.height):
            return False
        row = self.height - 1 - j
        return self.data[row * self.width + i] >= 250

    def is_clear(self, i: int, j: int, margin: int = 3) -> bool:
        for dj in range(-margin, margin + 1):
            for di in range(-margin, margin + 1):
                if not self.is_free(i + di, j + dj):
                    return False
        return True

    def world_to_cell(self, x: float, y: float) -> tuple[int, int]:
        return (
            int((x - self.origin_x) / self.resolution),
            int((y - self.origin_y) / self.resolution),
        )

    def cell_to_world(self, i: int, j: int) -> tuple[float, float]:
        return (
            self.origin_x + (i + 0.5) * self.resolution,
            self.origin_y + (j + 0.5) * self.resolution,
        )

    def nearest_free(self, i: int, j: int, radius: int = 12, margin: int = 0) -> tuple[int, int] | None:
        if self.is_clear(i, j, margin):
            return (i, j)
        best = None
        best_dist = None
        for dj in range(-radius, radius + 1):
            for di in range(-radius, radius + 1):
                ni, nj = i + di, j + dj
                if not self.is_clear(ni, nj, margin):
                    continue
                dist = di * di + dj * dj
                if best_dist is None or dist < best_dist:
                    best = (ni, nj)
                    best_dist = dist
        return best


_NEIGHBOURS = (
    (1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
    (1, 1, math.sqrt(2)), (1, -1, math.sqrt(2)),
    (-1, 1, math.sqrt(2)), (-1, -1, math.sqrt(2)),
)


def astar_cells(
    grid: GridMap,
    start_cell: tuple[int, int],
    goal_cell: tuple[int, int],
    margin: int = 0,
) -> list[tuple[int, int]]:
    """A* between two already-validated cells. Empty list when unreachable."""

    def heuristic(cell: tuple[int, int]) -> float:
        return math.hypot(cell[0] - goal_cell[0], cell[1] - goal_cell[1])

    open_heap: list[tuple[float, tuple[int, int]]] = [(heuristic(start_cell), start_cell)]
    came_from: dict[tuple[int, int], tuple[int, int]] = {}
    cost: dict[tuple[int, int], float] = {start_cell: 0.0}

    while open_heap:
        _, current = heapq.heappop(open_heap)
        if current == goal_cell:
            break
        for di, dj, step in _NEIGHBOURS:
            ni, nj = current[0] + di, current[1] + dj
            if not grid.is_clear(ni, nj, margin):
                continue
            # Do not cut corners through walls.
            if di != 0 and dj != 0:
                if not grid.is_clear(current[0] + di, current[1], margin) or not grid.is_clear(
                    current[0], current[1] + dj, margin
                ):
                    continue
            new_cost = cost[current] + step
            neighbour = (ni, nj)
            if new_cost < cost.get(neighbour, math.inf):
                cost[neighbour] = new_cost
                came_from[neighbour] = current
                heapq.heappush(open_heap, (new_cost + heuristic(neighbour), neighbour))

    if goal_cell not in came_from and goal_cell != start_cell:
        return []
    path = [goal_cell]
    while path[-1] != start_cell:
        path.append(came_from[path[-1]])
    path.reverse()
    return path


def astar(
    grid: GridMap,
    start_xy: tuple[float, float],
    goal_xy: tuple[float, float],
    clearance_cells: int = 3,
) -> list[tuple[float, float]]:
    margin = max(0, clearance_cells)
    start_cell = grid.nearest_free(*grid.world_to_cell(*start_xy), margin=margin)
    goal_cell = grid.nearest_free(*grid.world_to_cell(*goal_xy), margin=margin)
    if start_cell is None or goal_cell is None:
        return []
    cells = astar_cells(grid, start_cell, goal_cell, margin)
    return [grid.cell_to_world(i, j) for i, j in cells]


@dataclass
class RoutePlan:
    """A resampled route plus the goal that was actually used."""

    points: list[tuple[float, float]]
    goal: tuple[float, float]
    goal_adjusted: bool = False
    start: tuple[float, float] = (0.0, 0.0)
    start_adjusted: bool = False

    def length(self) -> float:
        return sum(
            math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(self.points, self.points[1:])
        )


def plan_route(
    grid: GridMap,
    start_xy: tuple[float, float],
    goal_xy: tuple[float, float],
    clearance_cells: int = 3,
    spacing: float = 0.35,
    snap_radius_cells: int = 12,
) -> RoutePlan | None:
    """Plan the minimum-cost route on the grid from any start to any goal.

    Both ends are snapped to the closest cell with the requested clearance, so
    a pose next to a wall or a waypoint on a prop still yields a usable route
    instead of ``None``. Returns ``None`` only when no route exists.
    """
    margin = max(0, clearance_cells)
    start_raw = grid.world_to_cell(*start_xy)
    goal_raw = grid.world_to_cell(*goal_xy)
    start_cell = grid.nearest_free(*start_raw, radius=snap_radius_cells, margin=margin)
    goal_cell = grid.nearest_free(*goal_raw, radius=snap_radius_cells, margin=margin)
    if start_cell is None or goal_cell is None:
        return None
    cells = astar_cells(grid, start_cell, goal_cell, margin)
    if not cells:
        return None
    points = resample([grid.cell_to_world(i, j) for i, j in cells], spacing=spacing)
    return RoutePlan(
        points=points,
        goal=grid.cell_to_world(*goal_cell),
        goal_adjusted=goal_cell != goal_raw,
        start=grid.cell_to_world(*start_cell),
        start_adjusted=start_cell != start_raw,
    )


def resample(path: list[tuple[float, float]], spacing: float = 0.35) -> list[tuple[float, float]]:
    """Keep points roughly every `spacing` metres, plus the goal."""
    if len(path) <= 2:
        return path
    out = [path[0]]
    last = path[0]
    for point in path[1:]:
        if math.hypot(point[0] - last[0], point[1] - last[1]) >= spacing:
            out.append(point)
            last = point
    if out[-1] != path[-1]:
        out.append(path[-1])
    return out
