"""Pure motion geometry helpers used by the deterministic skills."""

from __future__ import annotations

import math
from typing import Iterable

# Speed constants for the TurtleBot3 Burger (PLAN.md section 3).
MAX_LINEAR = 0.22
MAX_ANGULAR = 2.84
DEFAULT_LINEAR = 0.16
DEFAULT_ANGULAR = 0.80
SLOW_FACTOR = 0.45
CAREFUL_FACTOR = 0.35
FAST_FACTOR = 1.00

MAGNITUDE_FACTOR = {
    "barely": 0.25,
    "little": 0.5,
    "half": 0.5,
    "plenty": 1.5,
    "all": 2.0,
}

HEADING_RAD = {
    "east": 0.0,
    "north": math.pi / 2,
    "west": math.pi,
    "south": -math.pi / 2,
    # accepts Spanish labels from CORTEX as well
    "este": 0.0,
    "norte": math.pi / 2,
    "oeste": math.pi,
    "sur": -math.pi / 2,
}


def speed_factor(mods: Iterable[str]) -> float:
    factor = 1.0
    mods = set(mods or ())
    if "slow" in mods:
        factor = min(factor, SLOW_FACTOR)
    if "careful" in mods:
        factor = min(factor, CAREFUL_FACTOR)
    if "fast" in mods:
        factor = max(factor, FAST_FACTOR)
    return factor


def linear_speed(mods: Iterable[str]) -> float:
    return max(0.04, DEFAULT_LINEAR * speed_factor(mods))


def angular_speed(mods: Iterable[str]) -> float:
    return max(0.20, DEFAULT_ANGULAR * speed_factor(mods))


def wrap_angle(angle: float) -> float:
    """Wrap to (-pi, pi]."""
    return math.atan2(math.sin(angle), math.cos(angle))


def angle_error(target: float, current: float) -> float:
    return wrap_angle(target - current)


def yaw_from_quaternion(x: float, y: float, z: float, w: float) -> float:
    siny_cosp = 2.0 * (w * z + x * y)
    cosy_cosp = 1.0 - 2.0 * (y * y + z * z)
    return math.atan2(siny_cosp, cosy_cosp)


def approach_goal(
    x: float, y: float, yaw: float, standoff_m: float
) -> tuple[float, float, float]:
    """Pose `standoff_m` behind a waypoint that faces its object, same heading.

    Waypoint yaw is assumed to point at the object, so the robot approaches from
    the opposite direction and keeps facing the object.
    """
    return (
        x - standoff_m * math.cos(yaw),
        y - standoff_m * math.sin(yaw),
        yaw,
    )


def heading_to(x_from: float, y_from: float, x_to: float, y_to: float) -> float:
    return wrap_angle(math.atan2(y_to - y_from, x_to - x_from))


def front_min_range(
    ranges: Iterable[float], angle_min: float, angle_increment: float, half_width_deg: float = 20.0
) -> float | None:
    """Minimum finite range inside a front sector of the laser scan."""
    half = math.radians(half_width_deg)
    best: float | None = None
    for index, distance in enumerate(ranges):
        if distance is None:
            continue
        try:
            value = float(distance)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value) or value <= 0.0:
            continue
        angle = angle_min + index * angle_increment
        if abs(wrap_angle(angle)) <= half:
            if best is None or value < best:
                best = value
    return best


def rear_min_range(
    ranges: Iterable[float], angle_min: float, angle_increment: float, half_width_deg: float = 20.0
) -> float | None:
    half = math.radians(half_width_deg)
    best: float | None = None
    for index, distance in enumerate(ranges):
        try:
            value = float(distance)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value) or value <= 0.0:
            continue
        angle = angle_min + index * angle_increment
        if abs(wrap_angle(angle - math.pi)) <= half:
            if best is None or value < best:
                best = value
    return best
