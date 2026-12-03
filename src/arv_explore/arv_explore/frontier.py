"""Frontier exploration for an unknown house.

Pure Python (no ROS) so the law is unit-testable without Gazebo. The module
keeps its own occupancy grid in the convention used by ``nav_msgs/OccupancyGrid``
(``-1`` unknown, ``0`` free, ``100`` occupied) and exposes four pieces:

* :class:`Grid` — occupancy grid with world/cell conversion and a chamfer
  distance field for safe clearance;
* :func:`frontiers` / :func:`find_frontiers` — free cells next to unknown space,
  clustered and ranked by information gain / travel cost;
* :func:`plan_path` — A* over known-free cells with a hard clearance margin;
* :class:`FrontierExplorer` — the control law: choose, follow, sweep, blacklist,
  finish only when no reachable frontier is left;
* :func:`segment_rooms` — room-size connected components used as click
  suggestions by the labelling GUI.

The exploration route deliberately plans only on *known free* cells: an unknown
cell may be a wall, so the robot never drives into it. As SLAM reveals the map,
the frontier moves forward and the same law continues.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import yaml

UNKNOWN = -1
FREE = 0
OCCUPIED = 100

_NEIGHBOURS_4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
_NEIGHBOURS_8 = (
    (1, 0, 1.0),
    (-1, 0, 1.0),
    (0, 1, 1.0),
    (0, -1, 1.0),
    (1, 1, math.sqrt(2.0)),
    (1, -1, math.sqrt(2.0)),
    (-1, 1, math.sqrt(2.0)),
    (-1, -1, math.sqrt(2.0)),
)


# ---------------------------------------------------------------------------
# Grid
# ---------------------------------------------------------------------------


@dataclass
class Grid:
    """Occupancy grid with row-major cells, ``j = 0`` at the map bottom."""

    width: int
    height: int
    resolution: float
    origin_x: float
    origin_y: float
    data: list[int]
    _clearance: list[float] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if len(self.data) != self.width * self.height:
            raise ValueError("grid data length does not match width*height")
        self._clearance = None

    # ------------------------------------------------------------------ load
    @classmethod
    def from_ros_map(cls, message) -> "Grid":
        """Build from a ``nav_msgs/OccupancyGrid`` (duck-typed for tests)."""
        info = message.info
        values: list[int] = []
        for value in message.data:
            if value < 0:
                values.append(UNKNOWN)
            elif value >= 50:
                values.append(OCCUPIED)
            else:
                values.append(FREE)
        return cls(
            width=int(info.width),
            height=int(info.height),
            resolution=float(info.resolution),
            origin_x=float(info.origin.position.x),
            origin_y=float(info.origin.position.y),
            data=values,
        )

    @classmethod
    def from_yaml(cls, yaml_path: str | Path) -> "Grid":
        """Load a ROS map YAML/PGM (``map_saver`` trinary convention)."""
        yaml_path = Path(yaml_path)
        meta = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        image = Path(meta.get("image", ""))
        if not image.is_absolute():
            image = yaml_path.parent / image
        width, height, pixels = _read_pgm(image)
        negate = bool(int(meta.get("negate", 0)))
        values: list[int] = []
        # PGM row 0 is the top of the map; j = 0 is the bottom.
        for row in range(height - 1, -1, -1):
            for column in range(width):
                raw = pixels[row * width + column]
                if negate:
                    raw = 255 - raw
                if raw >= 250:
                    values.append(FREE)
                elif raw <= 50:
                    values.append(OCCUPIED)
                else:
                    values.append(UNKNOWN)
        origin = meta.get("origin", [0.0, 0.0, 0.0])
        return cls(
            width=width,
            height=height,
            resolution=float(meta.get("resolution", 0.05)),
            origin_x=float(origin[0]),
            origin_y=float(origin[1]),
            data=values,
        )

    def copy(self) -> "Grid":
        return Grid(
            self.width,
            self.height,
            self.resolution,
            self.origin_x,
            self.origin_y,
            list(self.data),
        )

    # --------------------------------------------------------------- queries
    def index(self, i: int, j: int) -> int:
        return j * self.width + i

    def in_bounds(self, i: int, j: int) -> bool:
        return 0 <= i < self.width and 0 <= j < self.height

    def get(self, i: int, j: int) -> int:
        if not self.in_bounds(i, j):
            return OCCUPIED
        return self.data[j * self.width + i]

    def set(self, i: int, j: int, value: int) -> None:
        if self.in_bounds(i, j):
            self.data[j * self.width + i] = value
            self._clearance = None

    def is_free(self, i: int, j: int) -> bool:
        return self.get(i, j) == FREE

    def is_unknown(self, i: int, j: int) -> bool:
        return self.get(i, j) == UNKNOWN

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

    def known_free_cells(self) -> int:
        return sum(1 for value in self.data if value == FREE)

    def unknown_cells(self) -> int:
        return sum(1 for value in self.data if value == UNKNOWN)

    # ------------------------------------------------------------- clearance
    def clearance_cells(self) -> list[float]:
        """Chamfer distance (in cells) from every cell to a blocked cell.

        Unknown space counts as blocked: before it is observed it could be a
        wall, so a safe route never hugs it. The map border is blocked too.
        """
        if self._clearance is not None:
            return self._clearance

        width, height = self.width, self.height
        infinity = float("inf")
        distance = [infinity] * (width * height)
        heap: list[tuple[float, int, int]] = []

        def seed(i: int, j: int) -> None:
            index = j * width + i
            if distance[index] == 0.0:
                return
            distance[index] = 0.0
            heapq.heappush(heap, (0.0, i, j))

        for j in range(height):
            for i in range(width):
                if self.data[j * width + i] != FREE:
                    seed(i, j)
        for i in range(width):
            seed(i, 0)
            seed(i, height - 1)
        for j in range(height):
            seed(0, j)
            seed(width - 1, j)

        while heap:
            current, i, j = heapq.heappop(heap)
            if current > distance[j * width + i]:
                continue
            for di, dj, step in _NEIGHBOURS_8:
                ni, nj = i + di, j + dj
                if not (0 <= ni < width and 0 <= nj < height):
                    continue
                new_distance = current + step
                index = nj * width + ni
                if new_distance < distance[index]:
                    distance[index] = new_distance
                    heapq.heappush(heap, (new_distance, ni, nj))

        self._clearance = distance
        return distance

    def clearance_m(self, i: int, j: int) -> float:
        return self.clearance_cells()[self.index(i, j)] * self.resolution

    def is_clear(self, i: int, j: int, margin: int = 3) -> bool:
        if not self.is_free(i, j):
            return False
        if margin <= 0:
            return True
        return self.clearance_cells()[self.index(i, j)] >= margin

    def nearest_clear(
        self,
        i: int,
        j: int,
        radius: int = 8,
        margin: int = 3,
    ) -> tuple[int, int] | None:
        """Closest free cell with ``margin`` clearance around ``(i, j)``."""
        if self.is_clear(i, j, margin):
            return (i, j)
        best: tuple[int, int] | None = None
        best_score = math.inf
        for dj in range(-radius, radius + 1):
            for di in range(-radius, radius + 1):
                ni, nj = i + di, j + dj
                if not self.is_clear(ni, nj, margin):
                    continue
                score = di * di + dj * dj
                if score < best_score:
                    best = (ni, nj)
                    best_score = score
        return best


def _read_pgm(path: Path) -> tuple[int, int, bytes]:
    raw = path.read_bytes()
    if not raw.startswith(b"P5"):
        raise ValueError(f"{path} is not a binary PGM")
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
    width, height = int(tokens[0]), int(tokens[1])
    pixels = raw[index : index + width * height]
    if len(pixels) != width * height:
        raise ValueError(f"{path} is truncated")
    return width, height, pixels


# ---------------------------------------------------------------------------
# Frontiers
# ---------------------------------------------------------------------------


@dataclass
class Frontier:
    """A connected group of free cells that touch unknown space."""

    cells: tuple[tuple[int, int], ...]
    cell: tuple[int, int]  # safe representative, goal of the route
    gain: float  # frontier size plus nearby unknown area

    @property
    def size(self) -> int:
        return len(self.cells)


def frontier_cells(grid: Grid) -> list[tuple[int, int]]:
    """Known free cells with at least one unknown 4-neighbour."""
    found: list[tuple[int, int]] = []
    for j in range(grid.height):
        for i in range(grid.width):
            if not grid.is_free(i, j):
                continue
            for di, dj in _NEIGHBOURS_4:
                if grid.is_unknown(i + di, j + dj):
                    found.append((i, j))
                    break
    return found


def cluster_cells(
    cells: Sequence[tuple[int, int]],
    *,
    diagonal: bool = True,
) -> list[list[tuple[int, int]]]:
    """Connected components of a cell set (8-connected by default)."""
    pending = set(cells)
    neighbours = _NEIGHBOURS_8 if diagonal else ((di, dj, 0.0) for di, dj in _NEIGHBOURS_4)
    neighbours = tuple(neighbours)
    groups: list[list[tuple[int, int]]] = []
    while pending:
        start = pending.pop()
        group = [start]
        stack = [start]
        while stack:
            i, j = stack.pop()
            for di, dj, _ in neighbours:
                cell = (i + di, j + dj)
                if cell in pending:
                    pending.remove(cell)
                    group.append(cell)
                    stack.append(cell)
        groups.append(group)
    return groups


def _unknown_around(grid: Grid, cells: Iterable[tuple[int, int]], radius: int) -> int:
    unknown: set[tuple[int, int]] = set()
    for i, j in cells:
        for dj in range(-radius, radius + 1):
            for di in range(-radius, radius + 1):
                if di * di + dj * dj > radius * radius:
                    continue
                ni, nj = i + di, j + dj
                if grid.is_unknown(ni, nj):
                    unknown.add((ni, nj))
    return len(unknown)


def find_frontiers(
    grid: Grid,
    *,
    min_size: int = 3,
    margin: int = 3,
    info_radius_cells: int = 12,
) -> list[Frontier]:
    """Detect, cluster and score every frontier of the current map."""
    clusters = cluster_cells(frontier_cells(grid))
    frontiers: list[Frontier] = []
    for cluster in clusters:
        if len(cluster) < min_size:
            continue
        ci = sum(cell[0] for cell in cluster) / len(cluster)
        cj = sum(cell[1] for cell in cluster) / len(cluster)
        representative = grid.nearest_clear(
            int(round(ci)), int(round(cj)), radius=10, margin=margin
        )
        if representative is None:
            # Very tight frontier (narrow bathroom, furniture): fall back to a
            # smaller margin so the room is still covered.
            representative = grid.nearest_clear(
                int(round(ci)), int(round(cj)), radius=10, margin=max(1, margin - 1)
            )
        if representative is None:
            continue
        gain = float(len(cluster)) + 0.25 * _unknown_around(
            grid, cluster, info_radius_cells
        )
        frontiers.append(Frontier(tuple(cluster), representative, gain))
    frontiers.sort(key=lambda frontier: frontier.gain, reverse=True)
    return frontiers


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def plan_path(
    grid: Grid,
    start: tuple[float, float],
    goal_cell: tuple[int, int],
    *,
    margin: int = 3,
    soft_clearance_cells: float = 0.0,
    soft_cost_weight: float = 0.0,
) -> list[tuple[float, float]] | None:
    """A* over known-free cells, snapped to cells with the requested margin.

    ``soft_clearance_cells`` / ``soft_cost_weight`` add the same medial-axis
    cost used by the known-map planner: cells far from walls are cheaper, so
    the route runs down the middle of the corridor instead of hugging the
    margin. This is the red line the exploration robot actually follows.
    """
    start_cell = grid.nearest_clear(
        *grid.world_to_cell(*start), radius=10, margin=margin
    )
    if start_cell is None:
        return None
    goal = grid.nearest_clear(*goal_cell, radius=4, margin=margin)
    if goal is None:
        return None
    if start_cell == goal:
        return [grid.cell_to_world(*goal)]

    def heuristic(cell: tuple[int, int]) -> float:
        return math.hypot(cell[0] - goal[0], cell[1] - goal[1])

    clearance = grid.clearance_cells() if soft_clearance_cells > 0 else None

    def step_penalty(i: int, j: int) -> float:
        if clearance is None or soft_cost_weight <= 0:
            return 0.0
        distance = clearance[grid.index(i, j)]
        if distance >= soft_clearance_cells:
            return 0.0
        ratio = (soft_clearance_cells - distance) / soft_clearance_cells
        return soft_cost_weight * ratio * ratio

    open_heap: list[tuple[float, tuple[int, int]]] = [(heuristic(start_cell), start_cell)]
    came_from: dict[tuple[int, int], tuple[int, int]] = {}
    cost: dict[tuple[int, int], float] = {start_cell: 0.0}
    while open_heap:
        _, current = heapq.heappop(open_heap)
        if current == goal:
            break
        for di, dj, step in _NEIGHBOURS_8:
            ni, nj = current[0] + di, current[1] + dj
            if not grid.is_clear(ni, nj, margin):
                continue
            if di != 0 and dj != 0:
                # Do not squeeze diagonally between two blocked cells.
                if not grid.is_clear(current[0] + di, current[1], margin):
                    continue
                if not grid.is_clear(current[0], current[1] + dj, margin):
                    continue
            neighbour = (ni, nj)
            new_cost = cost[current] + step + step_penalty(ni, nj)
            if new_cost < cost.get(neighbour, math.inf):
                cost[neighbour] = new_cost
                came_from[neighbour] = current
                heapq.heappush(open_heap, (new_cost + heuristic(neighbour), neighbour))

    if goal not in came_from and goal != start_cell:
        return None
    cells = [goal]
    while cells[-1] != start_cell:
        cells.append(came_from[cells[-1]])
    cells.reverse()
    return resample_world([grid.cell_to_world(i, j) for i, j in cells])


def resample_world(
    points: Sequence[tuple[float, float]], spacing: float = 0.35
) -> list[tuple[float, float]]:
    """Keep start and goal and roughly one point every ``spacing`` metres."""
    if len(points) <= 2:
        return list(points)
    out = [points[0]]
    last = points[0]
    for point in points[1:]:
        if math.hypot(point[0] - last[0], point[1] - last[1]) >= spacing:
            out.append(point)
            last = point
    if out[-1] != points[-1]:
        out.append(points[-1])
    return out


# ---------------------------------------------------------------------------
# Control law
# ---------------------------------------------------------------------------


@dataclass
class ExplorerParams:
    """Tunables of the frontier law. All distances are metres."""

    min_frontier_cells: int = 4
    clearance_cells: int = 5
    # A lower margin is only used when explicitly enabled: the Burger radius is
    # 0.105 m, so 2 cells (0.10 m) is below the body and unsafe by default.
    fallback_clearance_cells: int = 0
    reach_tolerance_m: float = 0.20
    min_goal_distance_m: float = 0.15
    max_goal_age_s: float = 90.0
    blacklist_seconds: float = 30.0
    visited_radius_m: float = 1.0
    visited_gain_ratio: float = 1.5
    # Light travel-cost penalty: the user wants the next move to go deep into
    # unexplored space, not nibble the closest frontier.
    utility_distance_m: float = 6.0
    # Bonus for frontiers far from every already visited point (new rooms).
    novelty_bonus: float = 0.6
    novelty_distance_m: float = 5.0
    # Reward routes that run mostly through open space (few obstacles).
    open_ratio_weight: float = 0.4
    # Medial-axis cost: route down the centre of corridors, not on the margin.
    soft_clearance_cells: float = 14.0
    soft_cost_weight: float = 6.0
    info_radius_cells: int = 12
    min_known_free_cells: int = 40
    # Prefer the front-right opening when two frontiers have a similar
    # information/cost score. This is the user's "always to the right" rule,
    # but only as a tie-break: a pure right-hand wall follower can loop in open
    # rooms and is slower than a frontier utility with commitment.
    right_hand_bias: float = 0.20
    forward_bias: float = 0.10


@dataclass
class Target:
    frontier: Frontier
    goal: tuple[float, float]
    goal_cell: tuple[int, int]
    path: list[tuple[float, float]]
    selected_at: float
    last_seen: float
    margin: int
    utility: float = 0.0


@dataclass
class Visited:
    goal: tuple[float, float]
    gain: float
    at: float


@dataclass
class Decision:
    """One step of the law: what the executor should do next."""

    kind: str  # wait | explore | spin | done
    goal: tuple[float, float] | None = None
    path: list[tuple[float, float]] = field(default_factory=list)
    frontier: Frontier | None = None
    reason: str = ""
    stats: dict = field(default_factory=dict)


class FrontierExplorer:
    """Choose frontiers, sweep each room, stop when nothing is left to map."""

    def __init__(self, params: ExplorerParams | None = None) -> None:
        self.params = params or ExplorerParams()
        self._target: Target | None = None
        self._visited: list[Visited] = []
        self._blacklist: list[tuple[float, float, float, float]] = []  # x, y, until, radius
        self._last_goal: tuple[float, float] | None = None
        self._last_goal_at = 0.0
        self._spin_target: Target | None = None
        self._failures = 0
        self._started_at: float | None = None

    # ------------------------------------------------------------- reporting
    @property
    def target(self) -> Target | None:
        return self._target

    def stats(self, grid: Grid, now: float) -> dict:
        elapsed = 0.0 if self._started_at is None else max(0.0, now - self._started_at)
        known_free = grid.known_free_cells()
        unknown = grid.unknown_cells()
        return {
            "known_free_cells": known_free,
            "known_free_m2": round(known_free * grid.resolution**2, 2),
            "unknown_cells": unknown,
            "frontiers": len(find_frontiers(
                grid,
                min_size=self.params.min_frontier_cells,
                margin=self.params.clearance_cells,
                info_radius_cells=self.params.info_radius_cells,
            )) if grid else 0,
            "visited": len(self._visited),
            "failures": self._failures,
            "elapsed_s": round(elapsed, 2),
        }

    # ------------------------------------------------------------- lifecycle
    def notify_spin_done(self, now: float) -> None:
        """The executor swept 360 degrees at the target; mark it explored."""
        target = self._spin_target or self._target
        self._spin_target = None
        if target is None:
            return
        self._visited.append(
            Visited(target.goal, target.frontier.gain, target.selected_at)
        )
        self._last_goal = target.goal
        self._last_goal_at = now
        self._target = None

    def notify_failure(self, now: float, reason: str = "") -> None:
        """The executor could not reach the current goal; blacklist the area."""
        target = self._target
        if target is None:
            return
        self._failures += 1
        self._blacklist.append(
            (
                target.goal[0],
                target.goal[1],
                now + self.params.blacklist_seconds,
                max(0.9, 2.0 * self.params.reach_tolerance_m),
            )
        )
        self._target = None
        self._last_goal = target.goal
        self._last_goal_at = now

    # --------------------------------------------------------------- helpers
    def _is_blacklisted(self, x: float, y: float, now: float) -> bool:
        self._blacklist = [entry for entry in self._blacklist if entry[2] > now]
        return any(
            math.hypot(x - bx, y - by) <= radius
            for bx, by, _, radius in self._blacklist
        )

    def _is_visited(self, x: float, y: float, gain: float) -> bool:
        for visited in self._visited:
            if math.hypot(x - visited.goal[0], y - visited.goal[1]) > self.params.visited_radius_m:
                continue
            # A frontier that grew a lot means new space appeared behind it;
            # otherwise visiting it again would only repeat the same sweep.
            if gain <= visited.gain * self.params.visited_gain_ratio + 2.0:
                return True
        return False

    def _candidates(
        self, grid: Grid, pose: tuple[float, float, float], now: float
    ) -> list[Target]:
        frontiers = find_frontiers(
            grid,
            min_size=self.params.min_frontier_cells,
            # Cluster detection must not drop a tight door before the planner
            # gets to try the smaller margins below.
            margin=1,
            info_radius_cells=self.params.info_radius_cells,
        )
        candidates: list[Target] = []
        margins = [self.params.clearance_cells]
        if 0 < self.params.fallback_clearance_cells < self.params.clearance_cells:
            margins.append(self.params.fallback_clearance_cells)
        # Last resort: SLAM walls are 1-2 cells thicker than the plan, so a
        # real 0.8 m door can look like a 0.25 m gap. Margin 1 still asks for
        # one free cell around the path and lets the robot go through gaps it
        # physically fits, instead of ending the exploration at the door.
        if 1 not in margins:
            margins.append(1)
        for frontier in frontiers:
            # A frontier cluster can be the whole rim of a room, so its
            # centroid may sit in the middle of already-known space. Driving to
            # that centroid "reached" the frontier without touching unknown
            # space, and the cluster was then marked visited: the house was
            # declared complete after a few metres (the classic pizza map).
            # Use real frontier cells on the unknown boundary instead, nearest
            # first, and keep the first reachable one.
            # Prefer the frontier cell with the most clearance: that is the
            # centre of the door/opening, not a corner where the robot gets
            # stuck against the frame. Distance only breaks ties.
            clearance_field = grid.clearance_cells()

            def rank(cell: tuple[int, int]) -> tuple[float, float]:
                world = grid.cell_to_world(*cell)
                distance2 = (world[0] - pose[0]) ** 2 + (world[1] - pose[1]) ** 2
                return (-clearance_field[grid.index(*cell)], distance2)

            cells = sorted(frontier.cells, key=rank)
            path = None
            used_margin = margins[0]
            for cell in cells:
                world = grid.cell_to_world(*cell)
                distance = math.hypot(world[0] - pose[0], world[1] - pose[1])
                if distance < self.params.min_goal_distance_m:
                    continue
                if self._is_blacklisted(world[0], world[1], now):
                    continue
                if self._is_visited(world[0], world[1], frontier.gain):
                    continue
                for margin in margins:
                    path = plan_path(
                        grid,
                        (pose[0], pose[1]),
                        cell,
                        margin=margin,
                        soft_clearance_cells=self.params.soft_clearance_cells,
                        soft_cost_weight=self.params.soft_cost_weight,
                    )
                    if path is not None:
                        used_margin = margin
                        break
                if path is not None:
                    goal_cell = cell
                    break
            if path is None:
                continue
            goal = path[-1]
            path_length = sum(
                math.hypot(b[0] - a[0], b[1] - a[1])
                for a, b in zip(path, path[1:])
            )
            utility = frontier.gain / (
                1.0 + path_length / self.params.utility_distance_m
            )
            # Prefer frontiers far from everything already visited: that is
            # where the house is still unknown.
            if self._visited:
                nearest_visited = min(
                    math.hypot(goal[0] - v.goal[0], goal[1] - v.goal[1])
                    for v in self._visited
                )
                novelty = min(1.0, nearest_visited / self.params.novelty_distance_m)
                utility *= 1.0 + self.params.novelty_bonus * novelty
            # Prefer routes that stay in open space; a tight doorway is short
            # and only lowers the ratio a little.
            clearance = grid.clearance_cells()
            open_cells = 0
            for x, y in path:
                i, j = grid.world_to_cell(x, y)
                if 0 <= i < grid.width and 0 <= j < grid.height:
                    if clearance[grid.index(i, j)] >= self.params.clearance_cells:
                        open_cells += 1
            open_ratio = open_cells / max(1, len(path))
            utility *= (
                (1.0 - self.params.open_ratio_weight)
                + self.params.open_ratio_weight * open_ratio
            )
            # Front-right preference: negative bearing is clockwise/right.
            bearing = math.atan2(goal[1] - pose[1], goal[0] - pose[0])
            delta = math.atan2(
                math.sin(bearing - pose[2]), math.cos(bearing - pose[2])
            )
            right = max(0.0, -math.sin(delta))
            ahead = max(0.0, math.cos(delta))
            utility *= (
                1.0
                + self.params.right_hand_bias * right
                + self.params.forward_bias * ahead
            )
            # Hysteresis: keep heading toward the same area instead of
            # oscillating between two similar frontiers.
            if self._last_goal is not None and now - self._last_goal_at < self.params.blacklist_seconds:
                if math.hypot(goal[0] - self._last_goal[0], goal[1] - self._last_goal[1]) < 0.8:
                    utility *= 1.20
            candidates.append(
                Target(
                    frontier=frontier,
                    goal=goal,
                    goal_cell=goal_cell,
                    path=path,
                    selected_at=now,
                    last_seen=now,
                    margin=used_margin,
                    utility=utility,
                )
            )
        candidates.sort(key=lambda target: target.utility, reverse=True)
        return candidates

    # ------------------------------------------------------------------- law
    def update(
        self,
        grid: Grid | None,
        pose: tuple[float, float, float] | None,
        now: float,
    ) -> Decision:
        """Return the next action for the executor."""
        if self._started_at is None:
            self._started_at = now
        # Expired blacklist entries must not keep the law in "wait" forever.
        self._blacklist = [entry for entry in self._blacklist if entry[2] > now]
        if grid is None:
            return Decision("wait", reason="no map yet")
        if grid.known_free_cells() < self.params.min_known_free_cells:
            return Decision("wait", reason="map still empty")
        if pose is None:
            return Decision("wait", reason="no pose yet")

        target = self._target
        if target is not None:
            distance = math.hypot(pose[0] - target.goal[0], pose[1] - target.goal[1])
            if distance <= self.params.reach_tolerance_m:
                self._spin_target = target
                self._target = None
                return Decision(
                    "spin",
                    goal=target.goal,
                    frontier=target.frontier,
                    reason="frontier reached; sweep the room",
                    stats=self.stats(grid, now),
                )
            if now - target.selected_at > self.params.max_goal_age_s:
                self.notify_failure(now, "goal age")
            else:
                path = plan_path(
                    grid,
                    pose,
                    target.goal_cell,
                    margin=target.margin,
                    soft_clearance_cells=self.params.soft_clearance_cells,
                    soft_cost_weight=self.params.soft_cost_weight,
                )
                if path is None:
                    self.notify_failure(now, "path lost")
                else:
                    target.path = path
                    target.goal = path[-1]
                    target.last_seen = now
                    return Decision(
                        "explore",
                        goal=target.goal,
                        path=path,
                        frontier=target.frontier,
                        reason="continue to frontier",
                        stats=self.stats(grid, now),
                    )

        candidates = self._candidates(grid, pose, now)
        if candidates:
            best = candidates[0]
            self._target = best
            return Decision(
                "explore",
                goal=best.goal,
                path=best.path,
                frontier=best.frontier,
                reason=f"frontier gain={best.frontier.gain:.2f}",
                stats=self.stats(grid, now),
            )

        # Nothing reachable right now. A temporary blacklist may expire and a
        # new frontier may appear: wait instead of declaring the house done.
        if self._blacklist:
            return Decision(
                "wait",
                reason="frontiers temporarily blacklisted",
                stats=self.stats(grid, now),
            )
        return Decision(
            "done",
            reason="no reachable frontier left",
            stats=self.stats(grid, now),
        )


# ---------------------------------------------------------------------------
# Room suggestions for the labelling GUI
# ---------------------------------------------------------------------------


@dataclass
class RoomRegion:
    cells: tuple[tuple[int, int], ...]
    centroid: tuple[float, float]
    area_m2: float
    max_clearance_m: float

    @property
    def size(self) -> int:
        return len(self.cells)


def segment_rooms(
    grid: Grid,
    *,
    door_width_m: float = 0.85,
    safety_margin_m: float = 0.075,
    min_area_m2: float = 1.0,
) -> list[RoomRegion]:
    """Split known free space into room-like regions.

    The cut threshold is half the door width plus a safety margin: free cells
    with less clearance than that are passages/narrow spots and are removed,
    which separates rooms connected by doors. The rest is assigned to the
    nearest remaining seed with a multi-source BFS. This is a suggestion for
    the GUI, not a semantic classifier: the user decides the real name.
    """
    free = [(i, j) for j in range(grid.height) for i in range(grid.width) if grid.is_free(i, j)]
    if not free:
        return []
    clearance = grid.clearance_cells()
    cut_cells = max(
        2,
        math.ceil((door_width_m / 2.0 + safety_margin_m) / grid.resolution),
    )
    seeds = [cell for cell in free if clearance[grid.index(*cell)] >= cut_cells]
    if not seeds:
        # Small map: keep the most open cells instead of returning nothing.
        best = max(clearance[grid.index(*cell)] for cell in free)
        seeds = [cell for cell in free if clearance[grid.index(*cell)] >= best * 0.85]

    # Connected seeds are one room core.
    seed_groups = cluster_cells(seeds)
    labels: dict[tuple[int, int], int] = {}
    queue: list[tuple[int, int]] = []
    for label, group in enumerate(seed_groups):
        for cell in group:
            labels[cell] = label
            queue.append(cell)
    # Multi-source BFS: every free cell belongs to the nearest room core.
    head = 0
    while head < len(queue):
        i, j = queue[head]
        head += 1
        label = labels[(i, j)]
        for di, dj in _NEIGHBOURS_4:
            cell = (i + di, j + dj)
            if cell in labels or not grid.is_free(*cell):
                continue
            labels[cell] = label
            queue.append(cell)

    regions: dict[int, list[tuple[int, int]]] = {}
    for cell, label in labels.items():
        regions.setdefault(label, []).append(cell)
    result: list[RoomRegion] = []
    for cells in regions.values():
        area = len(cells) * grid.resolution**2
        if area < min_area_m2:
            continue
        cx = sum(grid.cell_to_world(i, j)[0] for i, j in cells) / len(cells)
        cy = sum(grid.cell_to_world(i, j)[1] for i, j in cells) / len(cells)
        peak = max(clearance[grid.index(*cell)] for cell in cells) * grid.resolution
        result.append(RoomRegion(tuple(cells), (cx, cy), area, peak))
    result.sort(key=lambda region: region.area_m2, reverse=True)
    return result
