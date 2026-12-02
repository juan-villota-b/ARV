"""Deterministic mapping route.

Two modes:
  * ``use_nav2=true``: visit every named room with SLAM + Nav2 (localization
    comes from SLAM's map->odom transform).
  * ``use_nav2=false``: plan with A* on the ground-truth plan map and drive
    with wheel odometry. This is the default for mapping because the SLAM map
    starts empty: Nav2 cannot plan to rooms that are still unknown, and narrow
    corridors are fragile. SLAM still builds the saved map.
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import rclpy
import yaml
from geometry_msgs.msg import TwistStamped
from lifecycle_msgs.srv import GetState
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import OccupancyGrid, Odometry
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Bool, String
from tf2_ros import Buffer, TransformListener

from arv_core.motion import (
    angle_error,
    front_min_range,
    heading_to,
    rear_min_range,
    yaw_from_quaternion,
)
from arv_core.site import Site
from arv_explore.grid_planner import GridMap, astar, resample


class MapRoute(Node):
    def __init__(self) -> None:
        super().__init__("map_route")
        self.declare_parameter("site_path", "")
        self.declare_parameter("use_nav2", True)
        self.declare_parameter("gt_map", "")
        self.declare_parameter("timeout_s", 240.0)
        self.declare_parameter("spin_turns", 1.0)
        self.declare_parameter("angular_speed", 0.9)
        self.declare_parameter("linear_speed", 0.11)
        self.declare_parameter("start_delay_s", 2.0)
        self.declare_parameter("settle_s", 6.0)
        self.declare_parameter("warmup_forward_m", 0.0)
        self.declare_parameter("stuck_timeout_s", 15.0)
        self.declare_parameter("recovery_attempts", 3)
        self.declare_parameter("path_lookahead_m", 0.28)
        self.declare_parameter("path_spacing_m", 0.35)
        self.declare_parameter("rooms", "")
        self.declare_parameter("skip_start_radius", 0.6)

        site_path = self.get_parameter("site_path").value
        if not site_path:
            raise RuntimeError("parameter site_path is required")
        self.site = Site.load(site_path)
        self._use_nav2 = bool(self.get_parameter("use_nav2").value)
        self._linear = float(self.get_parameter("linear_speed").value)

        self._map_cells = 0
        self._odom: Odometry | None = None
        self._scan: LaserScan | None = None
        self._grid: GridMap | None = None
        if not self._use_nav2:
            gt = str(self.get_parameter("gt_map").value)
            if not gt:
                slug = self.site.name
                gt = str(Path(site_path).resolve().parent.parent / "maps" / f"{slug}_gt.yaml")
            self._grid = GridMap.load(gt)
            self.get_logger().info(f"odom route on ground-truth map {gt}")

        self.cmd_pub = self.create_publisher(TwistStamped, "/cmd_vel", 10)
        self.progress_pub = self.create_publisher(String, "/arv/mapping_progress", 10)
        self.done_pub = self.create_publisher(Bool, "/arv/mapping_done", 10)
        map_qos = QoSProfile(depth=1)
        map_qos.durability = DurabilityPolicy.TRANSIENT_LOCAL
        self.create_subscription(OccupancyGrid, "/map", self._on_map, map_qos)
        self.create_subscription(Odometry, "/odom", self._on_odom, 20)
        self.create_subscription(LaserScan, "/scan", self._on_scan, 10)

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.client = ActionClient(self, NavigateToPose, "navigate_to_pose")
        self.lifecycle_client = self.create_client(GetState, "/bt_navigator/get_state")
        self.exit_code = 0

    # ------------------------------------------------------------- callbacks
    def _on_map(self, msg: OccupancyGrid) -> None:
        self._map_cells = sum(1 for value in msg.data if value >= 0)

    def _on_odom(self, msg: Odometry) -> None:
        self._odom = msg

    def _on_scan(self, msg: LaserScan) -> None:
        self._scan = msg

    def _spin_once(self, seconds: float = 0.05) -> None:
        rclpy.spin_once(self, timeout_sec=seconds)

    def _pose(self) -> tuple[float, float, float] | None:
        if not self._use_nav2:
            if self._odom is None:
                return None
            pose = self._odom.pose.pose
            return (
                pose.position.x,
                pose.position.y,
                yaw_from_quaternion(
                    pose.orientation.x,
                    pose.orientation.y,
                    pose.orientation.z,
                    pose.orientation.w,
                ),
            )
        for source, target in (("map", "base_footprint"), ("map", "base_link")):
            try:
                transform = self.tf_buffer.lookup_transform(source, target, rclpy.time.Time())
                translation = transform.transform.translation
                rotation = transform.transform.rotation
                return (
                    translation.x,
                    translation.y,
                    yaw_from_quaternion(rotation.x, rotation.y, rotation.z, rotation.w),
                )
            except Exception:  # noqa: BLE001
                continue
        return None

    def _bt_active(self) -> bool:
        if not self.lifecycle_client.service_is_ready():
            return False
        future = self.lifecycle_client.call_async(GetState.Request())
        deadline = time.monotonic() + 1.0
        while not future.done() and time.monotonic() < deadline:
            self._spin_once(0.05)
        if not future.done() or future.result() is None:
            return False
        return future.result().current_state.id == 3

    def _wait_ready(self) -> bool:
        self.get_logger().info(
            f"waiting for SLAM map and {'Nav2' if self._use_nav2 else 'odometry'} ..."
        )
        deadline = time.monotonic() + 120.0
        last_check = 0.0
        while time.monotonic() < deadline:
            self._spin_once(0.1)
            if time.monotonic() - last_check > 1.0:
                last_check = time.monotonic()
                if self._map_cells <= 500 or self._pose() is None:
                    continue
                if self._use_nav2:
                    if self.client.server_is_ready() and self._bt_active():
                        self.get_logger().info(
                            f"ready: {self._map_cells} map cells, Nav2 active"
                        )
                        return True
                else:
                    self.get_logger().info(
                        f"ready: {self._map_cells} map cells, odometry available"
                    )
                    return True
        return False

    # ------------------------------------------------------------- primitives
    def _twist(self, linear: float = 0.0, angular: float = 0.0) -> TwistStamped:
        message = TwistStamped()
        message.header.frame_id = "base_footprint"
        message.twist.linear.x = float(linear)
        message.twist.angular.z = float(angular)
        return message

    def _stop(self) -> None:
        for _ in range(5):
            self.cmd_pub.publish(self._twist())
            self._spin_once(0.02)

    def _rotate_angle(self, angle: float, speed: float = 0.5, timeout: float = 12.0) -> bool:
        if abs(angle) < 1e-3:
            return True
        sign = 1.0 if angle >= 0 else -1.0
        target = abs(angle)
        pose = self._pose()
        if pose is None:
            return False
        last_yaw = pose[2]
        rotated = 0.0
        deadline = time.monotonic() + timeout
        while rotated < target and time.monotonic() < deadline:
            self.cmd_pub.publish(self._twist(0.0, sign * speed))
            self._spin_once(0.06)
            pose = self._pose()
            if pose is None:
                break
            rotated += abs(angle_error(pose[2], last_yaw))
            last_yaw = pose[2]
            if rotated > target * 1.25:
                break
        self._stop()
        return rotated >= target - 0.06

    def _rotate(self, turns: float) -> bool:
        if turns <= 0.0:
            return True
        speed = float(self.get_parameter("angular_speed").value)
        return self._rotate_angle(
            2.0 * math.pi * turns,
            speed=speed,
            timeout=max(18.0, 24.0 * turns),
        )

    def _clearance(self) -> float | None:
        if self._scan is None:
            return None
        return front_min_range(
            self._scan.ranges, self._scan.angle_min, self._scan.angle_increment, 25.0
        )

    def _rear_clearance(self) -> float | None:
        if self._scan is None:
            return None
        return rear_min_range(
            self._scan.ranges, self._scan.angle_min, self._scan.angle_increment, 25.0
        )

    def _drive_straight(self, distance: float, speed: float = 0.07) -> bool:
        """Drive a short straight segment on odometry, with front/rear guard."""
        if abs(distance) < 1e-3:
            return True
        sign = 1.0 if distance > 0 else -1.0
        target = abs(distance)
        start = self._pose()
        if start is None:
            return False
        traveled = 0.0
        deadline = time.monotonic() + 12.0
        while traveled < target and time.monotonic() < deadline:
            pose = self._pose()
            if pose is None:
                break
            traveled = math.hypot(pose[0] - start[0], pose[1] - start[1])
            clearance = self._clearance() if sign > 0 else self._rear_clearance()
            if clearance is not None and clearance < 0.13:
                break
            self.cmd_pub.publish(self._twist(sign * speed, 0.0))
            self._spin_once(0.06)
        self._stop()
        return traveled >= target - 0.04

    def _settle(self) -> None:
        settle = float(self.get_parameter("settle_s").value)
        if settle <= 0:
            return
        self.get_logger().info(f"settling {settle:.1f} s so SLAM fixes the map frame at the start pose")
        deadline = time.monotonic() + settle
        while time.monotonic() < deadline:
            self._spin_once(0.1)

    def _warmup(self) -> None:
        """Move straight before the first turn: anchors SLAM at the start yaw."""
        distance = float(self.get_parameter("warmup_forward_m").value)
        if distance <= 0:
            return
        clearance = self._clearance()
        if clearance is not None and clearance < max(0.60, distance + 0.40):
            self.get_logger().info(
                f"warmup skipped: obstacle at {clearance:.2f} m ahead"
            )
            return
        if self._drive_straight(distance, speed=0.06):
            self.get_logger().info(f"warmup: moved {distance:.2f} m straight")
        else:
            self.get_logger().warning("warmup could not complete; continuing")

    def _recover(self) -> None:
        """Back up and turn away when a path fails; then replan."""
        self._stop()
        rear = self._rear_clearance()
        if rear is None or rear > 0.20:
            self._drive_straight(-0.15, speed=0.06)
        self._rotate_angle(0.7, speed=0.45)
        self._stop()

    def _rotate_to_point(self, target: tuple[float, float], timeout: float = 9.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pose = self._pose()
            if pose is None:
                return False
            error = angle_error(
                heading_to(pose[0], pose[1], target[0], target[1]), pose[2]
            )
            if abs(error) < 0.12:
                self.cmd_pub.publish(self._twist())
                return True
            angular = max(-0.9, min(0.9, 1.4 * error))
            angular = math.copysign(max(0.35, abs(angular)), angular)
            self.cmd_pub.publish(self._twist(0.0, angular))
            self._spin_once(0.08)
        self.cmd_pub.publish(self._twist())
        return False

    def _follow_path(self, path: list[tuple[float, float]]) -> tuple[bool, str]:
        if not path:
            return False, "empty path"
        rate = 0.08
        for index, target in enumerate(path):
            if index == 0:
                continue
            if not self._rotate_to_point(target, timeout=6.0):
                self._stop()
                return False, f"cannot rotate toward {target}"
            deadline = time.monotonic() + 15.0
            while True:
                pose = self._pose()
                if pose is None:
                    self._stop()
                    return False, "odometry lost"
                distance = math.hypot(target[0] - pose[0], target[1] - pose[1])
                if distance < 0.12:
                    break
                if time.monotonic() > deadline:
                    self._stop()
                    return False, f"point timeout {distance:.2f} m before {target}"
                error = angle_error(
                    heading_to(pose[0], pose[1], target[0], target[1]), pose[2]
                )
                clearance = self._clearance()
                if clearance is not None and clearance < 0.10:
                    self._stop()
                    return False, f"obstacle {clearance:.2f} m ahead"
                linear = self._linear if abs(error) < 0.6 else 0.0
                angular = max(-0.8, min(0.8, 1.4 * error))
                self.cmd_pub.publish(self._twist(linear, angular))
                self._spin_once(rate)
        self._stop()
        return True, "ok"

    def _navigate(self, name: str, x: float, y: float, yaw: float) -> bool:
        if not self._use_nav2:
            if self._grid is None:
                return False
            attempts = max(1, int(self.get_parameter("recovery_attempts").value))
            spacing = float(self.get_parameter("path_spacing_m").value)
            for attempt in range(1, attempts + 1):
                pose = self._pose()
                if pose is None:
                    self.get_logger().error("no odometry for A* route")
                    return False
                path = resample(
                    astar(self._grid, (pose[0], pose[1]), (x, y)), spacing=spacing
                )
                if not path:
                    self.get_logger().error(
                        f"A* could not find a path to {name} ({x:.2f}, {y:.2f})"
                    )
                    return False
                self.get_logger().info(
                    f"driving to {name}: {len(path)} points (attempt {attempt}/{attempts})"
                )
                ok, reason = self._follow_path(path)
                if ok:
                    return True
                self.get_logger().warning(f"attempt {attempt} to {name} failed: {reason}")
                if attempt < attempts:
                    self._recover()
            return False

        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = "map"
        goal.pose.pose.position.x = float(x)
        goal.pose.pose.position.y = float(y)
        goal.pose.pose.orientation.z = math.sin(yaw / 2.0)
        goal.pose.pose.orientation.w = math.cos(yaw / 2.0)
        self.get_logger().info(f"navigating to {name} ({x:.2f}, {y:.2f})")
        send = self.client.send_goal_async(goal)
        deadline = time.monotonic() + 15.0
        while not send.done() and time.monotonic() < deadline:
            self._spin_once(0.05)
        if not send.done() or send.result() is None or not send.result().accepted:
            self.get_logger().error(f"goal to {name} rejected")
            return False
        handle = send.result()
        result_future = handle.get_result_async()
        deadline = time.monotonic() + float(self.get_parameter("timeout_s").value)
        while not result_future.done() and time.monotonic() < deadline:
            self._spin_once(0.05)
        if not result_future.done():
            self.get_logger().error(f"navigation to {name} timed out; cancelling")
            handle.cancel_goal_async()
            return False
        status = result_future.result().status
        self.get_logger().info(f"reached {name} (status {status})")
        return status == 4

    # ------------------------------------------------------------------- run
    def run(self) -> int:
        self._spin_once(1.0)
        delay = float(self.get_parameter("start_delay_s").value)
        if delay > 0:
            time.sleep(delay)
        if not self._wait_ready():
            self.get_logger().error("SLAM/odometry not ready; aborting mapping route")
            self.done_pub.publish(Bool(data=False))
            return 1
        self._settle()
        if not self._use_nav2:
            self._warmup()

        raw_rooms = str(self.get_parameter("rooms").value).strip()
        names = [item.strip() for item in raw_rooms.split(",") if item.strip()] if raw_rooms else None
        home = self.site.home()
        skip_radius = float(self.get_parameter("skip_start_radius").value)
        targets = []
        for name, waypoint in self.site.waypoints.items():
            if names is not None and name not in names:
                continue
            if home is not None and name == home.name:
                continue
            if math.hypot(waypoint.x, waypoint.y) < skip_radius:
                self.get_logger().info(f"skipping {name}: it is the start area")
                continue
            targets.append(waypoint)
        if not targets:
            self.get_logger().error("no waypoints to map")
            self.done_pub.publish(Bool(data=False))
            return 1

        turns = float(self.get_parameter("spin_turns").value)
        for index, waypoint in enumerate(targets):
            ok = self._navigate(waypoint.name, waypoint.x, waypoint.y, waypoint.yaw)
            if not ok:
                self.get_logger().error(f"route failed at {waypoint.name}")
                self.done_pub.publish(Bool(data=False))
                return 2
            self._rotate(turns)
            self.progress_pub.publish(
                String(
                    data=json.dumps(
                        {
                            "visited": index + 1,
                            "total": len(targets),
                            "place": waypoint.name,
                            "map_cells": self._map_cells,
                        }
                    )
                )
            )

        self.get_logger().info(f"mapping route complete: {len(targets)} places")
        self.done_pub.publish(Bool(data=True))
        return 0


def main(args=None) -> None:
    rclpy.init(args=args)
    node = None
    code = 1
    try:
        node = MapRoute()
        code = node.run()
    except KeyboardInterrupt:
        code = 130
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    sys.exit(code)
