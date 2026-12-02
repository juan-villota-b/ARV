"""Waypoint follower shared by the mapping route and the skill executor.

The follower is pure control logic: it receives a :class:`Robot` (pose, scan
clearance, velocity publisher, sleep and abort source) and a list of world
points, and drives the robot through them. Keeping it free of ROS makes it
unit-testable and keeps both entry points on the same shape of control.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Protocol

from . import motion


@dataclass(frozen=True)
class FollowParams:
    linear_speed: float = 0.12
    max_angular: float = 0.9
    min_angular: float = 0.35
    heading_gain: float = 1.4
    rotate_tolerance: float = 0.12
    point_tolerance: float = 0.12
    guard_m: float = 0.10
    rotate_timeout_s: float = 6.0
    point_timeout_s: float = 15.0
    goal_yaw_tolerance: float = 0.15
    goal_yaw_timeout_s: float = 10.0
    period_s: float = 0.08
    max_heading_error_for_forward: float = 0.6


class Robot(Protocol):
    """What the follower needs from its environment."""

    def pose(self) -> tuple[float, float, float] | None:
        """Current (x, y, yaw) in the map frame, or None."""

    def clearance(self) -> float | None:
        """Minimum range in front, or None when there is no scan."""

    def publish(self, linear: float, angular: float) -> None:
        """Send one velocity command."""

    def pause(self, seconds: float) -> None:
        """Advance time / process callbacks for at most ``seconds``."""

    def abort(self) -> str | None:
        """Return "stopped", "paused" or None."""


class PathFollower:
    def __init__(
        self,
        robot: Robot,
        params: FollowParams | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.robot = robot
        self.params = params or FollowParams()
        self.clock = clock

    # ------------------------------------------------------------------ api
    def follow(
        self,
        path: list[tuple[float, float]],
        deadline: float | None = None,
        goal_yaw: float | None = None,
    ) -> tuple[str, str]:
        """Drive ``path``; returns ("ok" | "stopped" | "paused" | "failed", reason)."""
        if not path:
            return "failed", "empty path"
        for index, target in enumerate(path):
            if index == 0:
                continue
            state = self.robot.abort()
            if state is not None:
                self.robot.publish(0.0, 0.0)
                return state, state
            if deadline is not None and self.clock() > deadline:
                self.robot.publish(0.0, 0.0)
                return "failed", "route deadline exceeded"
            pose = self.robot.pose()
            if pose is not None and math.hypot(target[0] - pose[0], target[1] - pose[1]) < self.params.point_tolerance:
                continue
            status, reason = self._rotate_to_point(target)
            if status != "ok":
                return status, reason
            status, reason = self._advance_to_point(target, deadline)
            if status != "ok":
                return status, reason
        if goal_yaw is not None:
            status, reason = self._rotate_to_heading(goal_yaw)
            if status != "ok":
                return status, reason
        self.robot.publish(0.0, 0.0)
        return "ok", "ok"

    # ------------------------------------------------------------- segments
    def _rotate_to_point(self, target: tuple[float, float]) -> tuple[str, str]:
        params = self.params
        deadline = self.clock() + params.rotate_timeout_s
        while True:
            state = self.robot.abort()
            if state is not None:
                self.robot.publish(0.0, 0.0)
                return state, state
            pose = self.robot.pose()
            if pose is None:
                self.robot.publish(0.0, 0.0)
                return "failed", "pose lost"
            error = motion.angle_error(
                motion.heading_to(pose[0], pose[1], target[0], target[1]), pose[2]
            )
            if abs(error) < params.rotate_tolerance:
                self.robot.publish(0.0, 0.0)
                return "ok", "ok"
            if self.clock() > deadline:
                self.robot.publish(0.0, 0.0)
                return "failed", f"cannot rotate toward {self._fmt(target)}"
            self.robot.publish(0.0, self._angular(error))
            self.robot.pause(params.period_s)

    def _rotate_to_heading(self, target_yaw: float) -> tuple[str, str]:
        params = self.params
        deadline = self.clock() + params.goal_yaw_timeout_s
        while True:
            state = self.robot.abort()
            if state is not None:
                self.robot.publish(0.0, 0.0)
                return state, state
            pose = self.robot.pose()
            if pose is None:
                self.robot.publish(0.0, 0.0)
                return "failed", "pose lost"
            error = motion.angle_error(target_yaw, pose[2])
            if abs(error) < params.goal_yaw_tolerance:
                self.robot.publish(0.0, 0.0)
                return "ok", "ok"
            if self.clock() > deadline:
                self.robot.publish(0.0, 0.0)
                return "failed", f"cannot align to goal yaw {target_yaw:.2f}"
            self.robot.publish(0.0, self._angular(error))
            self.robot.pause(params.period_s)

    def _advance_to_point(
        self, target: tuple[float, float], route_deadline: float | None
    ) -> tuple[str, str]:
        params = self.params
        deadline = self.clock() + params.point_timeout_s
        while True:
            state = self.robot.abort()
            if state is not None:
                self.robot.publish(0.0, 0.0)
                return state, state
            pose = self.robot.pose()
            if pose is None:
                self.robot.publish(0.0, 0.0)
                return "failed", "pose lost"
            distance = math.hypot(target[0] - pose[0], target[1] - pose[1])
            if distance < params.point_tolerance:
                self.robot.publish(0.0, 0.0)
                return "ok", "ok"
            now = self.clock()
            if route_deadline is not None and now > route_deadline:
                self.robot.publish(0.0, 0.0)
                return "failed", "route deadline exceeded"
            if now > deadline:
                self.robot.publish(0.0, 0.0)
                return "failed", f"point timeout {distance:.2f} m before {self._fmt(target)}"
            error = motion.angle_error(
                motion.heading_to(pose[0], pose[1], target[0], target[1]), pose[2]
            )
            clearance = self.robot.clearance()
            if clearance is not None and clearance < params.guard_m:
                self.robot.publish(0.0, 0.0)
                return "failed", f"obstacle {clearance:.2f} m ahead"
            linear = params.linear_speed if abs(error) < params.max_heading_error_for_forward else 0.0
            self.robot.publish(linear, self._angular(error))
            self.robot.pause(params.period_s)

    # -------------------------------------------------------------- helpers
    def _angular(self, error: float) -> float:
        params = self.params
        angular = max(-params.max_angular, min(params.max_angular, params.heading_gain * error))
        return math.copysign(max(params.min_angular, abs(angular)), angular)

    @staticmethod
    def _fmt(point: tuple[float, float]) -> str:
        return f"({point[0]:.2f}, {point[1]:.2f})"
