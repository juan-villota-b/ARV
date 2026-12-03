"""Transient obstacles detected by the LiDAR while the robot is driving.

The reference map is static: a chair, a box or a person that appears while the
robot is moving is not in it, so A* would happily route through it. This module
keeps a short-lived memory of those detections and turns them into blocking
discs that :func:`arv_core.grid_planner.plan_route` can route around.

The memory is pure Python (no ROS) so the replanning decision is unit-tested:
the task manager only adds a hit when the follower reports a blocked front
sector, and prunes entries after ``ttl_s`` seconds without being seen again.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field

# TurtleBot3 Burger: the body is a 0.14 m box, so the circumscribed radius is
# sqrt(2) * 0.14 / 2 = 0.099 m; 0.113 m is the documented radius including the
# wheels/shell. The planner keeps the robot centre outside this radius plus the
# object radius plus the safety margin.
BURGER_RADIUS_M = 0.113

_BLOCKED_FRONT = re.compile(r"obstacle\s+([0-9]+(?:\.[0-9]+)?)\s*m\s+ahead")


@dataclass(frozen=True)
class DynamicObstacle:
    """A round obstacle the planner must avoid for a short time."""

    x: float
    y: float
    radius: float
    stamp: float
    hits: int = 1


def parse_blocked_distance(reason: str | None) -> float | None:
    """Front range from a follower ``blocked`` reason, or None.

    ``PathFollower`` reports ``"obstacle 0.24 m ahead"`` when the front sector
    stops the robot. Other blocked reasons (cross-track error, no progress, no
    room to rotate) do not identify a point in the map and must not inject a
    phantom obstacle.
    """
    if not reason:
        return None
    match = _BLOCKED_FRONT.search(reason)
    if match is None:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0.0 else None


@dataclass
class ObstacleMemory:
    """Short-lived set of LiDAR detections, merged and pruned by age."""

    ttl_s: float = 25.0
    merge_distance_m: float = 0.30
    default_radius_m: float = 0.113 + 0.12 + 0.05
    _items: list[DynamicObstacle] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self._items)

    def clear(self) -> None:
        self._items.clear()

    def circles(self) -> list[tuple[float, float, float]]:
        """(x, y, radius) discs for the route planner."""
        return [(item.x, item.y, item.radius) for item in self._items]

    def snapshot(self) -> list[DynamicObstacle]:
        return list(self._items)

    def add(
        self,
        x: float,
        y: float,
        radius: float | None = None,
        now: float | None = None,
    ) -> DynamicObstacle:
        """Insert one detection, merging it with a nearby recent one.

        Merging matters because the follower reports the same chair on every
        retry: growing a cloud of nearly identical discs would close the only
        free gap in a narrow corridor.
        """
        stamp = time.monotonic() if now is None else float(now)
        used_radius = self.default_radius_m if radius is None else float(radius)
        for index, item in enumerate(self._items):
            if math.hypot(item.x - x, item.y - y) <= self.merge_distance_m:
                count = item.hits + 1
                merged = DynamicObstacle(
                    x=(item.x * item.hits + x) / count,
                    y=(item.y * item.hits + y) / count,
                    radius=max(item.radius, used_radius),
                    stamp=stamp,
                    hits=count,
                )
                self._items[index] = merged
                return merged
        item = DynamicObstacle(x=float(x), y=float(y), radius=used_radius, stamp=stamp)
        self._items.append(item)
        return item

    def add_from_hit(
        self,
        pose: tuple[float, float, float],
        distance_m: float,
        object_radius_m: float = 0.12,
        safety_margin_m: float = 0.05,
        angle_rad: float = 0.0,
        now: float | None = None,
    ) -> DynamicObstacle:
        """Turn a LiDAR hit into a planning disc.

        ``distance_m`` is the range to the obstacle surface in the front
        sector. The obstacle centre is assumed to be one object radius beyond
        that point, along the scan direction; the planning radius covers the
        objective body plus the robot's circumscribed radius plus the margin.
        """
        x, y, yaw = pose
        heading = yaw + angle_rad
        centre = distance_m + object_radius_m
        radius = object_radius_m + BURGER_RADIUS_M + safety_margin_m
        return self.add(
            x + centre * math.cos(heading),
            y + centre * math.sin(heading),
            radius=radius,
            now=now,
        )

    def prune(self, now: float | None = None) -> None:
        stamp = time.monotonic() if now is None else float(now)
        self._items = [
            item for item in self._items if stamp - item.stamp <= self.ttl_s
        ]



def hit_is_known_wall(
    grid,
    pose: tuple[float, float, float],
    distance_m: float,
    clearance_m: float = 0.15,
) -> bool:
    """True when a LiDAR hit at ``distance_m`` lands on the static map's walls.

    The follower can report ``blocked`` because the front sector sees the wall
    of a sharp corner or a piece of furniture that is in the map. Such a hit
    must not become a transient obstacle: the route planner already knows the
    wall. The hit point is estimated along the robot heading; a cell that is
    occupied/unknown, or free but with less than ``clearance_m`` to a wall,
    counts as known static geometry.
    """
    x, y, yaw = pose
    hit_x = x + distance_m * math.cos(yaw)
    hit_y = y + distance_m * math.sin(yaw)
    cell = grid.world_to_cell(hit_x, hit_y)
    if not grid.is_free(*cell):
        return True
    return grid.clearance_m(*cell) < clearance_m
