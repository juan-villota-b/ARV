"""Pure-pursuit waypoint follower with a LiDAR safety envelope.

The follower is pure control logic: it receives a :class:`Robot` (pose, LiDAR
sectors, velocity publisher, sleep and abort source) and a list of world points,
and drives the robot through them. Keeping it free of ROS makes it
unit-testable and keeps both entry points on the same shape of control.

Control law
-----------
The robot follows a *carrot* point ``lookahead_m`` ahead of the projection of
its current pose on the path (pure pursuit). It keeps moving forward through
the waypoints instead of stopping and rotating in place at each one: in-place
turns are where the caster slips and the real pose drifts away from the taught
route. The heading error is corrected continuously, and the speed is reduced
with the front LiDAR range.

Safety
------
* The front sector slows the robot down before a wall and stops it at
  ``safety_stop_m``, which is larger than the Burger body.
* If the front is blocked the robot stops, backs up only when the rear is
  clear, and reports ``blocked`` so the caller can replan instead of driving
  blind.
* The final yaw is aligned only when the whole scan leaves room to rotate.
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
    min_linear_speed: float = 0.03
    max_angular: float = 0.9
    min_angular: float = 0.35
    heading_gain: float = 1.4
    lookahead_m: float = 0.30
    goal_tolerance: float = 0.10
    max_cross_track_m: float = 0.75
    # Safety distances from the LiDAR origin, metres. The Burger body has a
    # circumscribed radius of ~0.113 m, so stopping at 0.24 m leaves a full
    # body of margin before contact.
    safety_stop_m: float = 0.24
    safety_slow_m: float = 0.55
    front_half_width_deg: float = 30.0
    rear_half_width_deg: float = 25.0
    rotate_guard_m: float = 0.16
    # If the front is blocked but one side has room, turn toward that side
    # before declaring the route blocked. This is what lets the robot pass a
    # chair or a door frame that fits the body but not the frontal sector.
    avoidance_enabled: bool = True
    avoidance_side_m: float = 0.32
    avoidance_turn_speed: float = 0.65
    avoidance_max_steps: int = 10
    backup_m: float = 0.12
    backup_speed: float = 0.06
    stuck_timeout_s: float = 6.0
    stuck_progress_m: float = 0.03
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

    def sector_clearance(self, center_deg: float, half_width_deg: float = 25.0) -> float | None:
        """Minimum range in an arbitrary LiDAR sector, or None."""

    def min_clearance(self) -> float | None:
        """Minimum range in every direction, or None."""

    def publish(self, linear: float, angular: float) -> None:
        """Send one velocity command."""

    def pause(self, seconds: float) -> None:
        """Advance time / process callbacks for at most ``seconds``."""

    def abort(self) -> str | None:
        """Return "stopped", "paused" or None."""


@dataclass(frozen=True)
class _Segment:
    ax: float
    ay: float
    bx: float
    by: float
    length: float
    start: float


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
        # Pose and front range at the last "obstacle ahead" block, recorded
        # before the backup so the caller can place the hit in the map frame.
        self.last_block: tuple[tuple[float, float, float], float] | None = None

    # ------------------------------------------------------------------ api
    def follow(
        self,
        path: list[tuple[float, float]],
        deadline: float | None = None,
        goal_yaw: float | None = None,
    ) -> tuple[str, str]:
        """Drive ``path``; returns ("ok" | "stopped" | "paused" | "failed" | "blocked", reason)."""
        self.last_block = None
        if not path:
            return "failed", "empty path"
        if len(path) == 1:
            return self._finish(path[0], goal_yaw)
        segments = self._segments(path)
        if not segments:
            return "failed", "degenerate path"
        goal = path[-1]

        state = self.robot.abort()
        if state is not None:
            self.robot.publish(0.0, 0.0)
            return state, state

        last_progress = self.clock()
        best_distance = math.inf
        escape_steps = 0
        while True:
            state = self.robot.abort()
            if state is not None:
                self.robot.publish(0.0, 0.0)
                return state, state
            pose = self.robot.pose()
            if pose is None:
                self.robot.publish(0.0, 0.0)
                return "failed", "pose lost"
            now = self.clock()
            if deadline is not None and now > deadline:
                self.robot.publish(0.0, 0.0)
                return "failed", "route deadline exceeded"
            distance_to_goal = math.hypot(goal[0] - pose[0], goal[1] - pose[1])
            if distance_to_goal < self.params.goal_tolerance:
                break

            projection = self._project(segments, pose[0], pose[1])
            if projection is None:
                self.robot.publish(0.0, 0.0)
                return "failed", "path projection lost"
            along, cross_track = projection
            if cross_track > self.params.max_cross_track_m:
                self.robot.publish(0.0, 0.0)
                return "blocked", f"cross-track error {cross_track:.2f} m"
            carrot = self._point_at(segments, along + self.params.lookahead_m, path)

            error = motion.angle_error(
                motion.heading_to(pose[0], pose[1], carrot[0], carrot[1]), pose[2]
            )
            if abs(error) > self.params.max_heading_error_for_forward:
                # A sharp corner can put a wall inside the front sector while
                # the robot still has to turn away from it. Rotating first
                # avoids declaring a false obstacle; the all-round guard keeps
                # the turn itself safe.
                closest = self._min_clearance()
                if closest is not None and closest < self.params.rotate_guard_m:
                    self.robot.publish(0.0, 0.0)
                    return "blocked", f"no room to rotate ({closest:.2f} m)"
                self.robot.publish(0.0, math.copysign(self.params.min_angular, error))
            else:
                front = self._sector(0.0, self.params.front_half_width_deg)
                if front is not None and front < self.params.safety_stop_m:
                    # The wall may be the corner the path is turning around.
                    # If the carrot is clearly off-axis, rotate toward it
                    # instead of declaring a false obstacle; the all-round
                    # guard still protects the turn.
                    if abs(error) > 0.20:
                        closest = self._min_clearance()
                        if closest is not None and closest < self.params.rotate_guard_m:
                            self.robot.publish(0.0, 0.0)
                            return "blocked", f"no room to turn ({closest:.2f} m)"
                        self.robot.publish(
                            0.0, math.copysign(self.params.min_angular, error)
                        )
                        self.robot.pause(self.params.period_s)
                        continue
                    if escape_steps < self.params.avoidance_max_steps and self._try_escape():
                        escape_steps += 1
                        self.robot.pause(self.params.period_s)
                        continue
                    self.robot.publish(0.0, 0.0)
                    self.last_block = (pose, front)
                    rear = self._sector(180.0, self.params.rear_half_width_deg)
                    if rear is not None and rear > self.params.safety_stop_m:
                        self._back_up()
                    return "blocked", f"obstacle {front:.2f} m ahead"
                escape_steps = 0
                scale = self._speed_scale(front)
                speed = self.params.linear_speed * scale * max(0.35, math.cos(error))
                if speed > 0.0:
                    speed = max(self.params.min_linear_speed, speed)
                angular = max(
                    -self.params.max_angular,
                    min(self.params.max_angular, self.params.heading_gain * error),
                )
                if abs(angular) < self.params.min_angular and abs(error) > 0.03:
                    angular = math.copysign(self.params.min_angular, error)
                self.robot.publish(speed, angular)

            # Detect a physically stuck robot even when the wheels keep
            # turning: the pose stops changing and the LiDAR does not clear.
            if distance_to_goal < best_distance - self.params.stuck_progress_m:
                best_distance = distance_to_goal
                last_progress = now
            elif now - last_progress > self.params.stuck_timeout_s:
                self.robot.publish(0.0, 0.0)
                return "blocked", f"no progress for {now - last_progress:.1f} s"
            self.robot.pause(self.params.period_s)

        self.robot.publish(0.0, 0.0)
        return self._finish(goal, goal_yaw)

    def _finish(
        self, goal: tuple[float, float], goal_yaw: float | None
    ) -> tuple[str, str]:
        if goal_yaw is None:
            return "ok", "ok"
        status, reason = self._rotate_to_heading(goal_yaw)
        if status == "ok":
            return "ok", "ok"
        if status == "blocked":
            # The position goal is what matters for GOTO; a tight final pose
            # must not be reported as a navigation failure if the robot is
            # already there. APPROACH keeps the yaw when there is room.
            return "ok", f"goal reached; yaw not aligned: {reason}"
        return status, reason

    # ------------------------------------------------------------- segments
    @staticmethod
    def _segments(path: list[tuple[float, float]]) -> list[_Segment]:
        segments: list[_Segment] = []
        start = 0.0
        for (ax, ay), (bx, by) in zip(path, path[1:]):
            length = math.hypot(bx - ax, by - ay)
            if length < 1e-9:
                continue
            segments.append(_Segment(ax, ay, bx, by, length, start))
            start += length
        return segments

    @staticmethod
    def _project(
        segments: list[_Segment], x: float, y: float
    ) -> tuple[float, float] | None:
        best: tuple[float, float] | None = None
        for segment in segments:
            dx, dy = segment.bx - segment.ax, segment.by - segment.ay
            denominator = dx * dx + dy * dy
            t = 0.0 if denominator < 1e-12 else (
                (x - segment.ax) * dx + (y - segment.ay) * dy
            ) / denominator
            t = max(0.0, min(1.0, t))
            px, py = segment.ax + t * dx, segment.ay + t * dy
            cross = math.hypot(x - px, y - py)
            along = segment.start + t * segment.length
            if best is None or cross < best[1]:
                best = (along, cross)
        return best

    @staticmethod
    def _point_at(
        segments: list[_Segment],
        distance: float,
        path: list[tuple[float, float]],
    ) -> tuple[float, float]:
        if distance <= 0.0:
            return path[0]
        for segment in segments:
            if distance <= segment.start + segment.length:
                t = (distance - segment.start) / segment.length
                return (
                    segment.ax + t * (segment.bx - segment.ax),
                    segment.ay + t * (segment.by - segment.ay),
                )
        return path[-1]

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
            closest = self._min_clearance()
            if closest is not None and closest < params.rotate_guard_m:
                self.robot.publish(0.0, 0.0)
                return "blocked", f"no room to align yaw ({closest:.2f} m)"
            angular = max(-params.max_angular, min(params.max_angular, params.heading_gain * error))
            if abs(angular) < params.min_angular:
                angular = math.copysign(params.min_angular, error)
            self.robot.publish(0.0, angular)
            self.robot.pause(params.period_s)

    # --------------------------------------------------------------- safety
    def _back_up(self) -> None:
        params = self.params
        deadline = self.clock() + params.backup_m / max(params.backup_speed, 0.01)
        while self.clock() < deadline:
            state = self.robot.abort()
            if state is not None:
                break
            rear = self._sector(180.0, params.rear_half_width_deg)
            if rear is not None and rear < params.safety_stop_m:
                break
            self.robot.publish(-params.backup_speed, 0.0)
            self.robot.pause(params.period_s)
        self.robot.publish(0.0, 0.0)

    # -------------------------------------------------------------- helpers
    def _try_escape(self) -> bool:
        """Turn one step toward the freer side when the front is blocked."""
        params = self.params
        if not params.avoidance_enabled:
            return False
        left = self._sector(90.0, 35.0)
        right = self._sector(-90.0, 35.0)
        if left is None and right is None:
            return False
        if left is None:
            side = -1.0
        elif right is None:
            side = 1.0
        else:
            # Prefer the right-hand opening on a tie (the user's rule).
            side = -1.0 if right >= left else 1.0
        clearance = right if side < 0 else left
        if clearance is None or clearance < params.avoidance_side_m:
            return False
        closest = self._min_clearance()
        if closest is not None and closest < params.rotate_guard_m:
            return False
        self.robot.publish(0.0, side * params.avoidance_turn_speed)
        return True

    def _sector(self, center_deg: float, half_width_deg: float) -> float | None:
        reader = getattr(self.robot, "sector_clearance", None)
        if reader is not None:
            return reader(center_deg, half_width_deg)
        if abs(center_deg) < 1.0:
            return self.robot.clearance()
        return None

    def _min_clearance(self) -> float | None:
        reader = getattr(self.robot, "min_clearance", None)
        if reader is not None:
            return reader()
        values = [
            value
            for value in (
                self._sector(0.0, 30.0),
                self._sector(90.0, 30.0),
                self._sector(-90.0, 30.0),
                self._sector(180.0, 30.0),
            )
            if value is not None
        ]
        return min(values) if values else None

    def _speed_scale(self, front: float | None) -> float:
        params = self.params
        if front is None:
            return 1.0
        if front >= params.safety_slow_m:
            return 1.0
        if front <= params.safety_stop_m:
            return 0.0
        return (front - params.safety_stop_m) / (params.safety_slow_m - params.safety_stop_m)
