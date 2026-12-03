"""Occupancy-grid A* used by the deterministic routes.

Pure Python (no ROS), so it is unit-testable. Grid values follow the ROS map
convention: 0 = occupied, 254 = free, 205 = unknown.

Two entry points:

* :func:`astar` — world points from start to goal, no resampling.
* :func:`plan_route` — the executor-friendly wrapper: snaps start and goal to
  clear cells, runs A* and resamples the path for a waypoint follower.

The distance-to-obstacle field is cached on the map: ``is_clear`` is O(1) and
A* can prefer cells away from walls without scanning a square around every
neighbour.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# (x, y, radius) discs of obstacles seen by the LiDAR but absent from the map.
DynamicObstacles = Sequence[tuple[float, float, float]]


@dataclass
class GridMap:
    width: int
    height: int
    resolution: float
    origin_x: float
    origin_y: float
    data: bytes
    _clearance: list[float] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        self._clearance = None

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

    def clearance_cells(self) -> list[float]:
        """Distance in cells from every cell to the nearest blocked cell.

        The map border and every occupied cell are sources. Distances use an
        8-connected chamfer metric (1, sqrt(2)), which approximates Euclidean
        distance and is conservative enough for path clearance. Cached because
        both ``is_clear`` and A* use it on every expansion.
        """
        cached = self._clearance
        if cached is not None:
            return cached

        width, height = self.width, self.height
        infinity = float("inf")
        dist = [infinity] * (width * height)
        heap: list[tuple[float, int, int]] = []

        def seed(i: int, j: int) -> None:
            index = j * width + i
            if dist[index] == 0.0:
                return
            dist[index] = 0.0
            heapq.heappush(heap, (0.0, i, j))

        for j in range(height):
            row = height - 1 - j
            for i in range(width):
                if self.data[row * width + i] < 250:
                    seed(i, j)
        # Outside the image is not traversable either: seed the map border so
        # free cells next to the edge are not treated as open space.
        for i in range(width):
            seed(i, 0)
            seed(i, height - 1)
        for j in range(height):
            seed(0, j)
            seed(width - 1, j)

        while heap:
            distance, i, j = heapq.heappop(heap)
            if distance > dist[j * width + i]:
                continue
            for di, dj, step in _NEIGHBOURS:
                ni, nj = i + di, j + dj
                if not (0 <= ni < width and 0 <= nj < height):
                    continue
                new_distance = distance + step
                index = nj * width + ni
                if new_distance < dist[index]:
                    dist[index] = new_distance
                    heapq.heappush(heap, (new_distance, ni, nj))

        self._clearance = dist
        return dist

    def clearance_m(self, i: int, j: int) -> float:
        """Approximate distance in metres from a cell to the nearest wall."""
        if not (0 <= i < self.width and 0 <= j < self.height):
            return 0.0
        return self.clearance_cells()[j * self.width + i] * self.resolution

    def is_clear(self, i: int, j: int, margin: int = 3) -> bool:
        if not (0 <= i < self.width and 0 <= j < self.height):
            return False
        if margin <= 0:
            return self.is_free(i, j)
        return self.clearance_cells()[j * self.width + i] >= margin

    def world_to_cell(self, x: float, y: float) -> tuple[int, int]:
        return (
            math.floor((x - self.origin_x) / self.resolution),
            math.floor((y - self.origin_y) / self.resolution),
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


def _nearest_obstacle_distance(
    x: float, y: float, obstacles: DynamicObstacles
) -> float:
    """Distance from a point to the closest dynamic-obstacle surface.

    Negative when the point is inside a disc; ``inf`` with no obstacles.
    """
    best = math.inf
    for ox, oy, radius in obstacles:
        distance = math.hypot(x - ox, y - oy) - radius
        if distance < best:
            best = distance
    return best


def astar_cells(
    grid: GridMap,
    start_cell: tuple[int, int],
    goal_cell: tuple[int, int],
    margin: int = 0,
    soft_clearance_cells: float = 0.0,
    soft_cost_weight: float = 0.0,
    dynamic_obstacles: DynamicObstacles = (),
) -> list[tuple[int, int]]:
    """A* between two already-validated cells. Empty list when unreachable.

    ``soft_clearance_cells`` and ``soft_cost_weight`` add a smooth penalty to
    cells close to a wall, so the route prefers corridor centres instead of
    hugging the minimum hard margin. The heuristic stays admissible because
    every edge cost is at least its geometric step.

    ``dynamic_obstacles`` are transient discs (LiDAR detections not present in
    the reference map). A cell inside a disc is rejected, except while the
    robot is escaping one: moving to a cell farther from the disc centre is
    allowed so a detection cannot trap the robot against the obstacle.
    """

    def heuristic(cell: tuple[int, int]) -> float:
        return math.hypot(cell[0] - goal_cell[0], cell[1] - goal_cell[1])

    clearance = grid.clearance_cells() if soft_clearance_cells > 0 else None

    def step_penalty(i: int, j: int) -> float:
        if clearance is None or soft_cost_weight <= 0:
            return 0.0
        distance = clearance[j * grid.width + i]
        if distance >= soft_clearance_cells:
            return 0.0
        ratio = (soft_clearance_cells - distance) / soft_clearance_cells
        return soft_cost_weight * ratio * ratio

    open_heap: list[tuple[float, tuple[int, int]]] = [(heuristic(start_cell), start_cell)]
    came_from: dict[tuple[int, int], tuple[int, int]] = {}
    cost: dict[tuple[int, int], float] = {start_cell: 0.0}

    while open_heap:
        _, current = heapq.heappop(open_heap)
        if current == goal_cell:
            break
        current_x, current_y = grid.cell_to_world(*current)
        current_obstacle_distance = (
            _nearest_obstacle_distance(current_x, current_y, dynamic_obstacles)
            if dynamic_obstacles
            else math.inf
        )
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
            if dynamic_obstacles:
                neighbour_x, neighbour_y = grid.cell_to_world(ni, nj)
                neighbour_distance = _nearest_obstacle_distance(
                    neighbour_x, neighbour_y, dynamic_obstacles
                )
                if neighbour_distance < 0.0 and neighbour_distance <= current_obstacle_distance:
                    continue
            new_cost = cost[current] + step + step_penalty(ni, nj)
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
    soft_clearance_cells: float = 0.0,
    soft_cost_weight: float = 0.0,
    dynamic_obstacles: DynamicObstacles = (),
) -> list[tuple[float, float]]:
    margin = max(0, clearance_cells)
    start_cell = grid.nearest_free(*grid.world_to_cell(*start_xy), margin=margin)
    goal_cell = grid.nearest_free(*grid.world_to_cell(*goal_xy), margin=margin)
    if start_cell is None or goal_cell is None:
        return []
    cells = astar_cells(
        grid,
        start_cell,
        goal_cell,
        margin,
        soft_clearance_cells=soft_clearance_cells,
        soft_cost_weight=soft_cost_weight,
        dynamic_obstacles=dynamic_obstacles,
    )
    return [grid.cell_to_world(i, j) for i, j in cells]


@dataclass
class RoutePlan:
    """A resampled route plus the goal that was actually used."""

    points: list[tuple[float, float]]
    goal: tuple[float, float]
    goal_adjusted: bool = False
    start: tuple[float, float] = (0.0, 0.0)
    start_adjusted: bool = False
    clearance_cells: int = 0
    min_clearance_m: float = 0.0
    dynamic_obstacles: int = 0

    def length(self) -> float:
        return sum(
            math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(self.points, self.points[1:])
        )


def route_clearance_m(
    grid: GridMap, points: list[tuple[float, float]], sample_m: float | None = None
) -> float:
    """Minimum wall clearance along every segment of a polyline, in metres.

    Sampling only the waypoints is not enough: a straight shortcut between two
    safe cells can pass closer to a corner than either endpoint. This samples
    the segment every half cell (or ``sample_m``).
    """
    if not points:
        return 0.0
    clearance = grid.clearance_cells()
    width = grid.width
    if len(points) == 1:
        i, j = grid.world_to_cell(points[0][0], points[0][1])
        if not (0 <= i < grid.width and 0 <= j < grid.height):
            return 0.0
        return clearance[j * width + i] * grid.resolution
    step = max(grid.resolution * 0.5, sample_m or 0.0)
    best = math.inf
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        length = math.hypot(x2 - x1, y2 - y1)
        samples = max(1, int(math.ceil(length / step)))
        for index in range(samples + 1):
            ratio = index / samples
            i, j = grid.world_to_cell(x1 + (x2 - x1) * ratio, y1 + (y2 - y1) * ratio)
            if not (0 <= i < grid.width and 0 <= j < grid.height):
                return 0.0
            value = clearance[j * width + i] * grid.resolution
            if value < best:
                best = value
    return best if best != math.inf else 0.0


def plan_route(
    grid: GridMap,
    start_xy: tuple[float, float],
    goal_xy: tuple[float, float],
    clearance_cells: int = 3,
    spacing: float = 0.35,
    snap_radius_cells: int = 12,
    soft_clearance_cells: float = 0.0,
    soft_cost_weight: float = 0.0,
    min_clearance_m: float = 0.0,
    dynamic_obstacles: DynamicObstacles = (),
) -> RoutePlan | None:
    """Plan the minimum-cost route on the grid from any start to any goal.

    Both ends are snapped to the closest cell with the requested clearance, so
    a pose next to a wall or a waypoint on a prop still yields a usable route
    instead of ``None``. ``soft_clearance_cells`` makes the route prefer the
    centre of corridors; ``min_clearance_m`` densifies the polyline until its
    continuous clearance reaches the requested safety margin.
    ``dynamic_obstacles`` are transient LiDAR detections to route around.
    Returns ``None`` only when no route exists.
    """
    margin = max(0, clearance_cells)
    start_raw = grid.world_to_cell(*start_xy)
    goal_raw = grid.world_to_cell(*goal_xy)
    start_cell = grid.nearest_free(*start_raw, radius=snap_radius_cells, margin=margin)
    goal_cell = grid.nearest_free(*goal_raw, radius=snap_radius_cells, margin=margin)
    if start_cell is None or goal_cell is None:
        return None
    cells = astar_cells(
        grid,
        start_cell,
        goal_cell,
        margin,
        soft_clearance_cells=soft_clearance_cells,
        soft_cost_weight=soft_cost_weight,
        dynamic_obstacles=dynamic_obstacles,
    )
    if not cells:
        return None
    cell_points = [grid.cell_to_world(i, j) for i, j in cells]
    used_spacing = max(grid.resolution, spacing)
    points = resample(cell_points, spacing=used_spacing)
    measured = route_clearance_m(grid, points)
    # A tighter resample follows the safe cell path more closely. Stop when the
    # requested margin is met or the path is already sampled at cell size.
    while min_clearance_m > 0 and measured < min_clearance_m and used_spacing > grid.resolution:
        used_spacing = max(grid.resolution, used_spacing / 2.0)
        points = resample(cell_points, spacing=used_spacing)
        measured = route_clearance_m(grid, points)
    return RoutePlan(
        points=points,
        goal=grid.cell_to_world(*goal_cell),
        goal_adjusted=goal_cell != goal_raw,
        start=grid.cell_to_world(*start_cell),
        start_adjusted=start_cell != start_raw,
        clearance_cells=margin,
        min_clearance_m=measured,
        dynamic_obstacles=len(dynamic_obstacles),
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
