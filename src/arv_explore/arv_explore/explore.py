"""ROS 2 executor for the frontier exploration law.

The node consumes SLAM's ``/map`` and the ``map -> base_footprint`` transform,
asks :class:`arv_explore.frontier.FrontierExplorer` what to do and drives the
TurtleBot3 directly with ``/cmd_vel`` (``TwistStamped`` in Lyrical). It spins
360 degrees at every frontier so SLAM sees the whole room before moving on, and
stops only when the law reports that no reachable frontier remains.

It is deliberately independent from Nav2 and from the known-map route: the
house is unknown, so the exploration controller plans on the SLAM map it is
building. A LiDAR guard still stops the base before contact.
"""

from __future__ import annotations

import json
import math
import sys
import time

import rclpy
from geometry_msgs.msg import PoseStamped, TwistStamped
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Bool, String
from tf2_ros import Buffer, TransformListener

from arv_explore.frontier import (
    ExplorerParams,
    FrontierExplorer,
    Grid,
)


def wrap_angle(angle: float) -> float:
    return math.atan2(math.sin(angle), math.cos(angle))


def yaw_from_quaternion(x: float, y: float, z: float, w: float) -> float:
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def sector_min_range(
    scan: LaserScan,
    center_deg: float = 0.0,
    half_angle_deg: float = 25.0,
) -> float | None:
    """Closest valid reading in a sector, in metres."""
    if scan is None or not scan.ranges:
        return None
    center = math.radians(center_deg)
    half = math.radians(half_angle_deg)
    best = math.inf
    angle = scan.angle_min
    for value in scan.ranges:
        if abs(wrap_angle(angle - center)) <= half and math.isfinite(value):
            if value >= scan.range_min:
                best = min(best, float(value))
        angle += scan.angle_increment
    return None if best == math.inf else best


def front_min_range(scan: LaserScan, half_angle_deg: float = 25.0) -> float | None:
    return sector_min_range(scan, 0.0, half_angle_deg)


class Explore(Node):
    def __init__(self) -> None:
        super().__init__("explore")
        # Exploration law.
        self.declare_parameter("min_frontier_cells", 4)
        self.declare_parameter("clearance_cells", 5)
        self.declare_parameter("fallback_clearance_cells", 2)
        self.declare_parameter("reach_tolerance_m", 0.20)
        self.declare_parameter("max_goal_age_s", 90.0)
        self.declare_parameter("blacklist_seconds", 30.0)
        self.declare_parameter("min_known_free_cells", 40)
        # Motion. The LiDAR is a full 360 degrees scanner, so a full turn per
        # frontier adds no information and only wastes time; the sweep is only
        # kept (optionally) for the initial scan. Drive continuously with a
        # carrot lookahead instead of stopping at every resampled waypoint.
        self.declare_parameter("linear_speed", 0.18)
        # Turn at 0.6 rad/s: with scans every 0.25 s (slam_mapping.yaml) that is
        # 0.15 rad between scans, inside the 0.35 rad coarse search of the scan
        # matcher. At 0.9 rad/s the matcher could lose the scan and the map
        # drifted/rotated 15-20 degrees.
        self.declare_parameter("angular_speed", 0.60)
        self.declare_parameter("spin_turns", 0.0)
        self.declare_parameter("spin_speed", 0.50)
        # The LiDAR is 360 degrees: an initial spin adds no information and,
        # while the base rotates in place, small TF/scan timestamp offsets make
        # SLAM accumulate a global rotation (the map appeared tilted ~15 deg).
        self.declare_parameter("initial_spin_turns", 0.0)
        self.declare_parameter("front_guard_m", 0.17)
        self.declare_parameter("reach_point_m", 0.15)
        self.declare_parameter("lookahead_m", 0.45)
        self.declare_parameter("settle_s", 4.0)
        self.declare_parameter("warmup_forward_m", 0.15)
        self.declare_parameter("start_delay_s", 2.0)
        self.declare_parameter("stuck_timeout_s", 15.0)
        self.declare_parameter("max_runtime_s", 900)
        self.declare_parameter("wait_map_timeout_s", 90.0)
        self.declare_parameter("status_period_s", 1.0)
        self.declare_parameter("use_odom_fallback", True)
        self.declare_parameter("trajectory_path", "")

        params = ExplorerParams(
            min_frontier_cells=int(self.get_parameter("min_frontier_cells").value),
            clearance_cells=int(self.get_parameter("clearance_cells").value),
            fallback_clearance_cells=int(
                self.get_parameter("fallback_clearance_cells").value
            ),
            reach_tolerance_m=float(self.get_parameter("reach_tolerance_m").value),
            max_goal_age_s=float(self.get_parameter("max_goal_age_s").value),
            blacklist_seconds=float(self.get_parameter("blacklist_seconds").value),
            min_known_free_cells=int(self.get_parameter("min_known_free_cells").value),
        )
        self.explorer = FrontierExplorer(params)

        self._grid: Grid | None = None
        self._scan: LaserScan | None = None
        self._odom_pose: tuple[float, float, float] | None = None
        self._last_status = 0.0
        self._done = False
        self._finished_reason = ""
        self._last_decision = None

        transient = QoSProfile(depth=1)
        transient.durability = DurabilityPolicy.TRANSIENT_LOCAL
        self.cmd_pub = self.create_publisher(TwistStamped, "/cmd_vel", 10)
        self.status_pub = self.create_publisher(String, "/arv/exploration_status", 10)
        self.route_pub = self.create_publisher(Path, "/arv/route", transient)
        self.done_pub = self.create_publisher(Bool, "/arv/exploration_done", 10)
        self.create_subscription(OccupancyGrid, "/map", self._on_map, transient)
        self.create_subscription(LaserScan, "/scan", self._on_scan, 10)
        self.create_subscription(Odometry, "/odom", self._on_odom, 20)
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)

    # ------------------------------------------------------------- callbacks
    def _on_map(self, message: OccupancyGrid) -> None:
        try:
            self._grid = Grid.from_ros_map(message)
        except ValueError as error:  # malformed map: stop using it
            self.get_logger().error(f"invalid /map: {error}")
            self._grid = None

    def _on_scan(self, message: LaserScan) -> None:
        self._scan = message

    def _on_odom(self, message: Odometry) -> None:
        pose = message.pose.pose
        self._odom_pose = (
            pose.position.x,
            pose.position.y,
            yaw_from_quaternion(
                pose.orientation.x,
                pose.orientation.y,
                pose.orientation.z,
                pose.orientation.w,
            ),
        )

    # ---------------------------------------------------------------- helpers
    def stop(self, burst: int = 5) -> None:
        message = TwistStamped()
        message.header.frame_id = "base_footprint"
        for _ in range(max(1, burst)):
            self.cmd_pub.publish(message)
            rclpy.spin_once(self, timeout_sec=0.02)

    def _twist(self, linear: float = 0.0, angular: float = 0.0) -> TwistStamped:
        message = TwistStamped()
        message.header.stamp = self.get_clock().now().to_msg()
        message.header.frame_id = "base_footprint"
        message.twist.linear.x = float(linear)
        message.twist.angular.z = float(angular)
        return message

    def _pose(self) -> tuple[float, float, float] | None:
        for source, target in (("map", "base_footprint"), ("map", "base_link")):
            try:
                transform = self.tf_buffer.lookup_transform(
                    source, target, rclpy.time.Time()
                )
                translation = transform.transform.translation
                rotation = transform.transform.rotation
                return (
                    translation.x,
                    translation.y,
                    yaw_from_quaternion(rotation.x, rotation.y, rotation.z, rotation.w),
                )
            except Exception:  # noqa: BLE001 - TF not ready yet
                continue
        if bool(self.get_parameter("use_odom_fallback").value):
            return self._odom_pose
        return None

    def _front_clearance(self) -> float | None:
        return front_min_range(self._scan) if self._scan is not None else None

    def _sleep(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < deadline and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=min(0.05, max(0.0, deadline - time.monotonic())))

    def _wait_ready(self) -> bool:
        timeout = float(self.get_parameter("wait_map_timeout_s").value)
        deadline = time.monotonic() + timeout
        last_report = 0.0
        self.get_logger().info("waiting for /map and a pose from SLAM ...")
        while time.monotonic() < deadline and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.1)
            if self._grid is not None and self._pose() is not None:
                if time.monotonic() - last_report > 2.0:
                    self.get_logger().info(
                        f"map ready: {self._grid.known_free_cells()} known free cells"
                    )
                    last_report = time.monotonic()
                if self._grid.known_free_cells() >= int(
                    self.get_parameter("min_known_free_cells").value
                ):
                    return True
        return False

    # ---------------------------------------------------------------- motion
    def _spin(self, turns: float) -> bool:
        if turns <= 0.0:
            return True
        speed = float(self.get_parameter("spin_speed").value)
        target = 2.0 * math.pi * turns
        pose = self._pose()
        if pose is None:
            return False
        previous = pose[2]
        rotated = 0.0
        deadline = time.monotonic() + max(20.0, 3.0 * turns * 2.0 * math.pi / speed)
        while rotated < target and time.monotonic() < deadline and rclpy.ok():
            self.cmd_pub.publish(self._twist(0.0, speed))
            rclpy.spin_once(self, timeout_sec=0.05)
            pose = self._pose()
            if pose is None:
                break
            rotated += abs(wrap_angle(pose[2] - previous))
            previous = pose[2]
        self.stop()
        return rotated >= target * 0.95

    def _rotate_angle(self, angle: float, speed: float = 0.6, timeout: float = 4.0) -> bool:
        """Rotate a signed angle in place, without translating."""
        if abs(angle) < 1e-3:
            return True
        sign = 1.0 if angle >= 0 else -1.0
        target = abs(angle)
        pose = self._pose()
        if pose is None:
            return False
        previous = pose[2]
        rotated = 0.0
        deadline = time.monotonic() + timeout
        while rotated < target and time.monotonic() < deadline and rclpy.ok():
            self.cmd_pub.publish(self._twist(0.0, sign * speed))
            rclpy.spin_once(self, timeout_sec=0.05)
            pose = self._pose()
            if pose is None:
                break
            rotated += abs(wrap_angle(pose[2] - previous))
            previous = pose[2]
        self.stop()
        return rotated >= target - 0.08

    def _drive_straight(self, distance: float, speed: float = 0.10) -> bool:
        """Short guarded straight segment used for local obstacle escapes."""
        if abs(distance) < 1e-3:
            return True
        start = self._pose()
        if start is None:
            return False
        sign = 1.0 if distance > 0 else -1.0
        target = abs(distance)
        deadline = time.monotonic() + 6.0
        while rclpy.ok() and time.monotonic() < deadline:
            pose = self._pose()
            if pose is None:
                break
            if math.hypot(pose[0] - start[0], pose[1] - start[1]) >= target:
                self.stop()
                return True
            clearance = sector_min_range(self._scan, 0.0 if sign > 0 else 180.0, 30.0)
            if clearance is not None and clearance < float(self.get_parameter("front_guard_m").value):
                break
            self.cmd_pub.publish(self._twist(sign * speed, 0.0))
            rclpy.spin_once(self, timeout_sec=0.05)
        self.stop()
        return False

    def _drive_point(self, x: float, y: float) -> tuple[str, str]:
        """Drive to one waypoint. Returns (result, reason)."""
        linear_speed = float(self.get_parameter("linear_speed").value)
        angular_speed = float(self.get_parameter("angular_speed").value)
        reach = float(self.get_parameter("reach_point_m").value)
        guard = float(self.get_parameter("front_guard_m").value)
        stuck_timeout = float(self.get_parameter("stuck_timeout_s").value)
        last_progress = time.monotonic()
        last_distance = math.inf
        blocked_attempts = 0
        while rclpy.ok():
            pose = self._pose()
            if pose is None:
                return "fail", "pose lost"
            distance = math.hypot(x - pose[0], y - pose[1])
            if distance <= reach:
                self.cmd_pub.publish(self._twist())
                return "ok", "reached"
            if time.monotonic() - last_progress > stuck_timeout:
                self.stop()
                return "fail", f"stuck {distance:.2f} m before waypoint"
            if last_distance - distance > 0.03:
                last_distance = distance
                last_progress = time.monotonic()
            error = wrap_angle(math.atan2(y - pose[1], x - pose[0]) - pose[2])
            if abs(error) > 0.65:
                angular = max(-angular_speed, min(angular_speed, 1.7 * error))
                angular = math.copysign(max(0.35, abs(angular)), angular)
                self.cmd_pub.publish(self._twist(0.0, angular))
                rclpy.spin_once(self, timeout_sec=0.05)
                continue
            clearance = self._front_clearance()
            if clearance is not None and clearance < guard and abs(error) < 0.45:
                if blocked_attempts >= 3:
                    self.stop()
                    return "blocked", f"obstacle {clearance:.2f} m ahead"
                # Do not fail on the first chair leg: look at both sides and
                # turn toward the freer one, then retry the same route.
                left = sector_min_range(self._scan, 70.0, 35.0)
                right = sector_min_range(self._scan, -70.0, 35.0)
                left = -1.0 if left is None else left
                right = -1.0 if right is None else right
                turn = 0.7 if left >= right else -0.7
                self.get_logger().info(
                    f"obstacle {clearance:.2f} m ahead; turning {turn:+.1f} rad"
                )
                if blocked_attempts == 0:
                    rear = sector_min_range(self._scan, 180.0, 30.0)
                    if rear is None or rear > 0.28:
                        self._drive_straight(-0.18, speed=0.08)
                if not self._rotate_angle(turn, speed=0.6, timeout=4.0):
                    self.stop()
                    return "blocked", "could not turn away"
                # Move a little toward the free side so the same chair leg is
                # not directly ahead again; the next loop re-aims at the route.
                self._drive_straight(0.20, speed=0.10)
                blocked_attempts += 1
                last_progress = time.monotonic()
                continue
            angular = max(-angular_speed, min(angular_speed, 1.5 * error))
            linear = linear_speed * max(0.35, 1.0 - abs(error) / 0.9)
            self.cmd_pub.publish(self._twist(linear, angular))
            rclpy.spin_once(self, timeout_sec=0.05)
        return "fail", "shutdown"

    def _follow(self, path: list[tuple[float, float]]) -> tuple[str, str]:
        """Drive the whole path continuously with a carrot lookahead.

        Stopping at every resampled waypoint was the main reason exploration
        crawled: each 0.35 m hop cost a full stop, a turn in place and a new
        acceleration. The lookahead keeps the base moving, only cutting speed
        for the turns, and keeps the LiDAR guard and local escape as before.
        """
        linear_speed = float(self.get_parameter("linear_speed").value)
        angular_speed = float(self.get_parameter("angular_speed").value)
        reach = float(self.get_parameter("reach_point_m").value)
        guard = float(self.get_parameter("front_guard_m").value)
        stuck_timeout = float(self.get_parameter("stuck_timeout_s").value)
        lookahead = max(0.30, float(self.get_parameter("lookahead_m").value))
        goal = path[-1]
        index = 0
        last_progress = time.monotonic()
        best_distance = math.inf
        blocked_attempts = 0
        escape_sign = 0.0
        while rclpy.ok():
            pose = self._pose()
            if pose is None:
                return "fail", "pose lost"
            distance = math.hypot(goal[0] - pose[0], goal[1] - pose[1])
            if distance <= max(0.12, reach):
                self.cmd_pub.publish(self._twist())
                return "ok", "reached"
            now = time.monotonic()
            if distance < best_distance - 0.03:
                best_distance = distance
                last_progress = now
            elif now - last_progress > stuck_timeout:
                self.stop()
                return "fail", f"stuck {distance:.2f} m before waypoint"
            # Advance the carrot while the next path point is already close.
            while index < len(path) - 1:
                px, py = path[index]
                if math.hypot(px - pose[0], py - pose[1]) >= lookahead:
                    break
                index += 1
            tx, ty = (path[index] if index < len(path) - 1 else goal)
            error = wrap_angle(math.atan2(ty - pose[1], tx - pose[0]) - pose[2])
            clearance = self._front_clearance()
            if clearance is not None and clearance < guard and abs(error) < 0.50:
                if blocked_attempts >= 3:
                    self.stop()
                    return "blocked", f"obstacle {clearance:.2f} m ahead"
                # Do not fail on the first chair leg: pick the freer side once
                # and keep turning that way. Re-choosing the side on every
                # attempt made the robot oscillate in place in front of tight
                # furniture.
                if escape_sign == 0.0:
                    left = sector_min_range(self._scan, 75.0, 40.0)
                    right = sector_min_range(self._scan, -75.0, 40.0)
                    left = -1.0 if left is None else left
                    right = -1.0 if right is None else right
                    escape_sign = 1.0 if left >= right else -1.0
                turn = 0.9 * escape_sign
                self.get_logger().info(
                    f"obstacle {clearance:.2f} m ahead; turning {turn:+.1f} rad"
                )
                if blocked_attempts == 0:
                    rear = sector_min_range(self._scan, 180.0, 30.0)
                    if rear is None or rear > 0.28:
                        self._drive_straight(-0.18, speed=0.08)
                if not self._rotate_angle(turn, speed=0.6, timeout=5.0):
                    self.stop()
                    return "blocked", "could not turn away"
                # Move a little toward the free side so the same chair leg is
                # not directly ahead again; the next loop re-aims at the route.
                self._drive_straight(0.28, speed=0.10)
                blocked_attempts += 1
                last_progress = time.monotonic()
                best_distance = math.inf
                index = 0
                continue
            if abs(error) > 0.90:
                angular = math.copysign(
                    max(0.35, min(angular_speed, 1.7 * abs(error))), error
                )
                self.cmd_pub.publish(self._twist(0.0, angular))
            else:
                angular = max(-angular_speed, min(angular_speed, 1.5 * error))
                linear = linear_speed * max(0.30, 1.0 - abs(error) / 1.2)
                self.cmd_pub.publish(self._twist(linear, angular))
            if self._last_decision is not None:
                self._publish_status(self._last_decision)
            rclpy.spin_once(self, timeout_sec=0.05)
        return "fail", "shutdown"

    # ------------------------------------------------------------------- run
    def _publish_route(self, path) -> None:
        """Expose the current plan on /arv/route so RViz and the GUI draw it."""
        if not path:
            return
        message = Path()
        message.header.frame_id = "map"
        message.header.stamp = self.get_clock().now().to_msg()
        for x, y in path:
            pose = PoseStamped()
            pose.header = message.header
            pose.pose.position.x = float(x)
            pose.pose.position.y = float(y)
            pose.pose.orientation.w = 1.0
            message.poses.append(pose)
        self.route_pub.publish(message)

    def _publish_status(self, decision, force: bool = False) -> None:
        now = time.monotonic()
        period = float(self.get_parameter("status_period_s").value)
        if not force and now - self._last_status < period:
            return
        self._last_status = now
        pose = self._pose()
        payload = {
            "state": decision.kind,
            "reason": decision.reason,
            "pose": None if pose is None else [round(pose[0], 3), round(pose[1], 3), round(pose[2], 3)],
            "goal": None if decision.goal is None else [round(decision.goal[0], 3), round(decision.goal[1], 3)],
            "stats": decision.stats,
        }
        self.status_pub.publish(String(data=json.dumps(payload)))
        self._publish_route(decision.path)
        self._write_trajectory(pose, payload)

    def _write_trajectory(self, pose, payload: dict) -> None:
        path = str(self.get_parameter("trajectory_path").value)
        if not path or pose is None:
            return
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "time_s": round(self.get_clock().now().nanoseconds / 1e9, 3),
                            "x": round(pose[0], 4),
                            "y": round(pose[1], 4),
                            "yaw": round(pose[2], 4),
                            "state": payload["state"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        except OSError as error:
            self.get_logger().warning(f"cannot write trajectory: {error}", throttle_duration_sec=30.0)

    def run(self) -> int:
        self._sleep(float(self.get_parameter("start_delay_s").value))
        if not self._wait_ready():
            self.get_logger().error("no /map or pose before the timeout")
            self._finished_reason = "map/pose timeout"
            self.done_pub.publish(Bool(data=False))
            return 1

        settle = float(self.get_parameter("settle_s").value)
        self.stop()
        self._sleep(settle)
        warmup = float(self.get_parameter("warmup_forward_m").value)
        if warmup > 0:
            clearance = self._front_clearance()
            if clearance is None or clearance > warmup + 0.45:
                self.get_logger().info(f"warmup: {warmup:.2f} m straight before the first sweep")
                self._drive_straight(warmup, speed=0.06)
            else:
                self.get_logger().info(f"warmup skipped: obstacle at {clearance:.2f} m")
        initial_turns = float(self.get_parameter("initial_spin_turns").value)
        if initial_turns > 0:
            self.get_logger().info(f"initial sweep: {initial_turns:.1f} turns")
            if not self._spin(initial_turns):
                self.get_logger().warning("initial sweep did not complete; continuing")

        started = time.monotonic()
        max_runtime = float(self.get_parameter("max_runtime_s").value)
        last_mode = ""
        while rclpy.ok():
            if time.monotonic() - started > max_runtime:
                self.get_logger().warning("exploration timeout; stopping")
                self._finished_reason = "timeout"
                break
            pose = self._pose()
            grid = self._grid
            now = time.monotonic()
            decision = self.explorer.update(grid, pose, now)
            self._last_decision = decision
            self._publish_status(decision)
            if decision.kind == "done":
                self.get_logger().info(f"exploration complete: {decision.reason}")
                self._finished_reason = decision.reason
                self._done = True
                break
            if decision.kind == "wait":
                if last_mode != "wait":
                    self.get_logger().info(f"waiting: {decision.reason}")
                    last_mode = "wait"
                self.stop(burst=1)
                self._sleep(0.5)
                continue
            if decision.kind == "spin":
                self.get_logger().info(
                    f"frontier reached ({decision.goal[0]:.2f}, {decision.goal[1]:.2f}); continuing"
                )
                turns = float(self.get_parameter("spin_turns").value)
                if self._spin(turns):
                    self.explorer.notify_spin_done(now)
                else:
                    self.explorer.notify_failure(time.monotonic(), "sweep failed")
                continue
            # explore
            if last_mode != "explore":
                self.get_logger().info(
                    f"exploring: {len(decision.path)} waypoints to "
                    f"({decision.goal[0]:.2f}, {decision.goal[1]:.2f}) "
                    f"[{decision.reason}]"
                )
                last_mode = "explore"
            result, reason = self._follow(decision.path)
            if result == "ok":
                # The next update notices the arrival and returns "spin".
                continue
            self.get_logger().warning(f"route to frontier failed: {reason}")
            self.stop()
            self.explorer.notify_failure(now, reason)

        self.stop()
        if self._done:
            self.done_pub.publish(Bool(data=True))
            self.get_logger().info(f"done: {self._finished_reason}")
            return 0
        self.done_pub.publish(Bool(data=False))
        self.get_logger().error(f"exploration did not finish: {self._finished_reason}")
        return 2


def main(args=None) -> None:
    rclpy.init(args=args)
    node = None
    code = 1
    try:
        node = Explore()
        code = node.run()
    except KeyboardInterrupt:
        code = 130
    finally:
        if node is not None:
            node.stop(burst=10)
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    sys.exit(code)


if __name__ == "__main__":
    main()
