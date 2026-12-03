"""Task manager and deterministic skill executor.

Subscribes to contracts, validates them against the site and affordances, and
runs the resulting steps in a worker thread. STOP is handled synchronously in
the subscription callback: it cancels the Nav2 goal and publishes zero velocity
without waiting for the worker.
"""

from __future__ import annotations

import json
import math
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

import rclpy
from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped, TwistStamped
from nav2_msgs.action import NavigateToPose
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile
from rclpy.time import Time
from sensor_msgs.msg import LaserScan
from std_msgs.msg import Empty, String
from tf2_ros import Buffer, TransformListener

from arv_core import language, motion
from arv_core.affordances import Affordances
from arv_core.grid_planner import GridMap, plan_route
from arv_core.obstacles import ObstacleMemory, hit_is_known_wall, parse_blocked_distance
from arv_core.path_follow import FollowParams, PathFollower
from arv_core.planner import Plan, Step, plan as build_plan
from arv_core.site import Site, SiteError


@dataclass
class SkillResult:
    ok: bool
    status: str = "ok"
    detail: str = ""
    error: str | None = None


@dataclass
class Job:
    plan: Plan
    text: str = ""


class _RouteRobot:
    """Adapter that exposes the task manager as a ``path_follow.Robot``.

    The follower only needs pose, scan clearance, a velocity sink and the
    STOP/PAUSE source; keeping the adapter here leaves the control loop free
    of ROS and reusable by the mapping route.
    """

    def __init__(self, node: "TaskManager") -> None:
        self.node = node

    def pose(self) -> tuple[float, float, float] | None:
        return self.node._pose("map")

    def clearance(self) -> float | None:
        return self.sector_clearance(0.0, 25.0)

    def sector_clearance(self, center_deg: float, half_width_deg: float = 25.0) -> float | None:
        scan = self.node._last_scan
        if scan is None:
            return None
        return motion.sector_min_range(
            scan.ranges, scan.angle_min, scan.angle_increment, center_deg, half_width_deg
        )

    def min_clearance(self) -> float | None:
        return self.node._scan_min_range

    def publish(self, linear: float, angular: float) -> None:
        self.node.cmd_pub.publish(self.node._twist(linear, angular))

    def pause(self, seconds: float) -> None:
        self.node._sleep_controlled(seconds)

    def abort(self) -> str | None:
        if self.node._stop_event.is_set():
            return "stopped"
        if self.node._paused:
            return "paused"
        return None


class TaskManager(Node):
    def __init__(self) -> None:
        super().__init__("task_manager")
        self.declare_parameter("site_path", "")
        self.declare_parameter("affordances_path", "")
        self.declare_parameter("preempt_on_new_command", True)
        self.declare_parameter("control_hz", 20.0)
        self.declare_parameter("linear_speed_mps", motion.DEFAULT_LINEAR)
        self.declare_parameter("angular_speed_rps", motion.DEFAULT_ANGULAR)
        self.declare_parameter("goal_timeout_s", 120.0)
        self.declare_parameter("status_period_s", 1.0)
        self.declare_parameter("stop_zero_burst", 5)
        self.declare_parameter("route_nav", True)
        self.declare_parameter("route_clearance_cells", 5)
        self.declare_parameter("route_spacing_m", 0.20)
        self.declare_parameter("route_min_clearance_m", 0.18)
        self.declare_parameter("route_soft_clearance_cells", 8)
        self.declare_parameter("route_soft_cost_weight", 2.0)
        self.declare_parameter("route_attempts", 3)
        self.declare_parameter("route_linear_speed_mps", 0.12)
        self.declare_parameter("route_timeout_s", 180.0)
        # LiDAR detections that are not in the reference map (chairs, boxes,
        # people). They become short-lived A* discs and force a real-time
        # replan; after the TTL they expire so the robot does not avoid an
        # empty spot forever.
        self.declare_parameter("dynamic_obstacles", True)
        self.declare_parameter("dynamic_obstacle_ttl_s", 25.0)
        self.declare_parameter("dynamic_object_radius_m", 0.12)
        self.declare_parameter("dynamic_safety_margin_m", 0.05)
        # ``odom`` is the trusted pose in this simulation: the map origin is
        # the spawn pose and wheel odometry is exact while there is no contact.
        # ``localized`` switches to AMCL/TF when a real map correction is
        # wanted; ``auto`` prefers AMCL/TF and falls back to odometry.
        self.declare_parameter("pose_source", "odom")
        self.declare_parameter("max_pose_divergence_m", 0.5)

        site_path = self.get_parameter("site_path").value
        if not site_path:
            raise RuntimeError("parameter site_path is required")
        self.site = Site.load(site_path)
        self.affordances = Affordances.load(self.get_parameter("affordances_path").value or None)
        self.get_logger().info(
            f"site {self.site.name}: {len(self.site.waypoints)} places "
            f"({', '.join(self.site.known_places())})"
        )
        start_map = self.site.data.get("start_map") or [0.0, 0.0, 0.0]
        if any(abs(float(value)) > 1e-6 for value in start_map[:3]):
            self.get_logger().warning(
                f"site start_map is {start_map}; map pose uses odometry as if the "
                "spawn were the map origin, so this site would need an offset"
            )

        # Route planner: A* over the same occupancy map Nav2 uses. Every
        # navigating skill plans from its live pose, so any start works. The
        # clearance field is computed once at load; keeping the route away from
        # walls is what prevents the robot from grazing them.
        self._grid: GridMap | None = None
        self._grid_name = ""
        self._route_clearance = int(self.get_parameter("route_clearance_cells").value)
        self._route_spacing = float(self.get_parameter("route_spacing_m").value)
        self._route_min_clearance = float(self.get_parameter("route_min_clearance_m").value)
        self._route_soft_clearance = float(self.get_parameter("route_soft_clearance_cells").value)
        self._route_soft_weight = float(self.get_parameter("route_soft_cost_weight").value)
        self._route_attempts = max(1, int(self.get_parameter("route_attempts").value))
        self._route_speed = float(self.get_parameter("route_linear_speed_mps").value)
        self._route_timeout = float(self.get_parameter("route_timeout_s").value)
        self._dynamic_obstacles = bool(self.get_parameter("dynamic_obstacles").value)
        self._dynamic_object_radius = float(
            self.get_parameter("dynamic_object_radius_m").value
        )
        self._dynamic_safety_margin = float(
            self.get_parameter("dynamic_safety_margin_m").value
        )
        self._obstacle_memory = ObstacleMemory(
            ttl_s=float(self.get_parameter("dynamic_obstacle_ttl_s").value),
            default_radius_m=(
                self._dynamic_object_radius + 0.113 + self._dynamic_safety_margin
            ),
        )
        self._pose_source = str(self.get_parameter("pose_source").value)
        self._max_pose_divergence = float(self.get_parameter("max_pose_divergence_m").value)
        if bool(self.get_parameter("route_nav").value):
            map_path = self.site.map_path()
            if map_path is not None and map_path.exists():
                try:
                    self._grid = GridMap.load(map_path)
                    self._grid_name = map_path.name
                    self.get_logger().info(
                        f"route planner: A* on {map_path} "
                        f"({self._grid.width}x{self._grid.height} cells, "
                        f"clearance {self._route_clearance} cells)"
                    )
                    self._validate_site_clearance()
                except Exception as exc:  # noqa: BLE001 - planning degrades to Nav2
                    self.get_logger().warning(
                        f"route planner disabled: cannot load {map_path}: {exc}"
                    )
            else:
                self.get_logger().warning(
                    f"route planner disabled: site {self.site.name} has no readable map"
                )

        self._lock = threading.RLock()
        self._jobs: queue.Queue[Job] = queue.Queue()
        self._current_job: Job | None = None
        self._current_step: Step | None = None
        self._current_index = 0
        self._paused_job: Job | None = None
        self._paused_index = 0
        self._stop_event = threading.Event()
        self._paused = False
        self._pause_ack = threading.Event()
        self._resume_event = threading.Event()
        self._nav_goal_handle = None
        self._goal_handle_lock = threading.Lock()
        self._last_scan: LaserScan | None = None
        self._scan_min_range: float | None = None
        self._step_min_clearance: float | None = None
        self._last_odom: Odometry | None = None
        self._last_odom_monotonic = 0.0
        self._last_amcl: PoseWithCovarianceStamped | None = None
        self._last_amcl_monotonic = 0.0
        self._map_seen = False
        self._active_skill = "idle"
        self._last_result: dict[str, Any] = {}
        self._stop_latency_ms: float | None = None
        self._stop_count = 0
        self._shutdown = threading.Event()
        self._working_dir = None
        self._tf_buffer = Buffer()
        self._tf_listener = TransformListener(self._tf_buffer, self)
        self._tf_warned = False
        self._divergence_warned = False

        params = self.get_parameter
        self._linear = float(params("linear_speed_mps").value)
        self._angular = float(params("angular_speed_rps").value)
        self._control_hz = float(params("control_hz").value)
        self._goal_timeout = float(params("goal_timeout_s").value)

        group = ReentrantCallbackGroup()
        self.cmd_pub = self.create_publisher(TwistStamped, "/cmd_vel", 10)
        self.status_pub = self.create_publisher(String, "/arv/status", 10)
        self.result_pub = self.create_publisher(String, "/arv/skill_result", 10)
        self.plan_pub = self.create_publisher(String, "/arv/plan", 10)
        route_qos = QoSProfile(depth=1)
        route_qos.durability = DurabilityPolicy.TRANSIENT_LOCAL
        self.route_pub = self.create_publisher(Path, "/arv/route", route_qos)
        # Mirror the primary A* route on Nav2's standard /plan topic so the
        # stock RViz configuration (Path -> plan) draws it without edits.
        self.path_view_pub = self.create_publisher(Path, "/plan", 10)
        self._last_route: list[tuple[float, float]] = []
        self.create_subscription(String, "/arv/contract", self._on_contract, 10, callback_group=group)
        self.create_subscription(Empty, "/arv/stop", self._on_stop, 10, callback_group=group)
        self.create_subscription(String, "/arv/text", self._on_text, 10, callback_group=group)
        self.create_subscription(LaserScan, "/scan", self._on_scan, 10, callback_group=group)
        self.create_subscription(Odometry, "/odom", self._on_odom, 20, callback_group=group)
        self.create_subscription(
            PoseWithCovarianceStamped, "/amcl_pose", self._on_amcl, 10, callback_group=group
        )
        map_qos = QoSProfile(depth=1)
        map_qos.durability = DurabilityPolicy.TRANSIENT_LOCAL
        self.create_subscription(OccupancyGrid, "/map", self._on_map, map_qos, callback_group=group)

        self.nav_client = ActionClient(self, NavigateToPose, "navigate_to_pose", callback_group=group)
        self.create_timer(1.0 / max(self._control_hz, 1.0), self._control_tick)
        self.create_timer(float(params("status_period_s").value), self._publish_status)

        self._worker = threading.Thread(target=self._worker_loop, name="arv-worker", daemon=True)
        self._worker.start()
        self.get_logger().info("task manager ready")

    def _validate_site_clearance(self) -> None:
        """Fail loud when a waypoint is not reachable on this map."""
        if self._grid is None:
            return
        for waypoint in self.site.waypoints.values():
            cell = self._grid.world_to_cell(waypoint.x, waypoint.y)
            if not self._grid.is_free(*cell):
                self.get_logger().warning(
                    f"waypoint {waypoint.name} ({waypoint.x:.2f}, {waypoint.y:.2f}) "
                    "is not on a free cell of the map"
                )
            elif not self._grid.is_clear(*cell, margin=self._route_clearance):
                self.get_logger().warning(
                    f"waypoint {waypoint.name} has less than "
                    f"{self._route_clearance} cells of clearance; "
                    "the route planner will snap it to the closest safe cell"
                )

    # ------------------------------------------------------------- callbacks
    def _on_text(self, msg: String) -> None:
        # Belt and braces: the bridge also preempts, but a direct /arv/text
        # publisher (console, tests) must be able to stop the robot.
        if language.is_stop_command(msg.data or ""):
            self._on_stop(Empty())

    def _on_stop(self, _msg: Empty) -> None:
        received = time.perf_counter()
        with self._lock:
            self._stop_event.set()
            self._paused = False
            self._resume_event.set()
            while not self._jobs.empty():
                try:
                    self._jobs.get_nowait()
                except queue.Empty:
                    break
        # Publish the first zero command before anything else: this is the
        # number reported as STOP latency. The extra burst only keeps the
        # command alive against a late Nav2 controller tick.
        self.cmd_pub.publish(self._twist(0.0, 0.0))
        latency = (time.perf_counter() - received) * 1000.0
        self._cancel_nav_goal()
        self._publish_zero(burst=max(0, int(self.get_parameter("stop_zero_burst").value) - 1))
        with self._lock:
            self._stop_latency_ms = latency
            self._stop_count += 1
            self._active_skill = "stopped"
        self._last_result = {
            "status": "stopped",
            "latency_ms": round(latency, 3),
            "stamp": time.time(),
        }
        self._publish_route([])
        self.result_pub.publish(String(data=json.dumps(self._last_result)))
        self.get_logger().warning(f"STOP: zero velocity published in {latency:.2f} ms")

    def _on_contract(self, msg: String) -> None:
        try:
            contract = json.loads(msg.data)
        except json.JSONDecodeError as exc:
            self._emit_error(f"invalid contract JSON: {exc}")
            return

        context = self._planning_context()
        result = build_plan(contract, self.site, self.affordances, context)
        self.plan_pub.publish(
            String(
                data=json.dumps(
                    {"text": contract.get("_source_text"), "plan": result.to_dict()},
                    ensure_ascii=False,
                )
            )
        )
        if not result.accepted:
            if result.status == "review" and not contract.get("commands"):
                # CORTEX abstained ("gira", "otra vez", low confidence). It is
                # a valid clarification request, not a schema error.
                self._publish_result(
                    {
                        "status": "clarification",
                        "skill": "REVIEW",
                        "detail": "CORTEX needs a more specific order; nothing executed",
                        "plan": result.to_dict(),
                    }
                )
                return
            reason = "; ".join(result.errors)
            self._emit_error(f"contract rejected: {reason}")
            self._publish_result({"status": "rejected", "error": reason, "plan": result.to_dict()})
            return

        # PAUSE/RESUME act on the running job, they must not preempt it.
        # The worker sees _paused inside the current step, cancels the Nav2
        # goal and waits; RESUME re-executes that same step.
        skills = [step.skill for step in result.steps]
        if skills == ["PAUSE"]:
            with self._lock:
                self._paused = True
                if self._current_job is not None:
                    self._paused_job = self._current_job
                    self._paused_index = self._current_index
                self._stop_event.set()
            self._cancel_nav_goal()
            self._publish_zero(3)
            self.get_logger().info(
                "PAUSE: motion cancelled, job saved"
                + (f" at step {self._paused_index + 1}" if self._paused_job else "")
            )
            self._publish_result(
                {"status": "paused", "skill": "PAUSE", "detail": "waiting for RESUME"}
            )
            return
        if skills == ["RESUME"]:
            with self._lock:
                self._paused = False
                saved_job = self._paused_job
                saved_index = self._paused_index
                self._paused_job = None
                self._paused_index = 0
                self._stop_event.clear()
            if saved_job is not None:
                remaining = Plan(
                    accepted=True,
                    steps=saved_job.plan.steps[saved_index:],
                    errors=[],
                    warnings=list(saved_job.plan.warnings),
                    status=saved_job.plan.status,
                )
                self._jobs.put(Job(plan=remaining, text=saved_job.text))
                detail = f"reissuing step {saved_index + 1}/{len(saved_job.plan.steps)} of {saved_job.text!r}"
            else:
                detail = "no paused job; robot stays stopped"
            self._resume_event.set()
            self.get_logger().info(f"RESUME accepted: {detail}")
            self._publish_result({"status": "resumed", "skill": "RESUME", "detail": detail})
            return

        if self.get_parameter("preempt_on_new_command").value:
            with self._lock:
                self._paused_job = None
                self._paused_index = 0
                self._paused = False
                self._stop_event.set()
                while not self._jobs.empty():
                    try:
                        self._jobs.get_nowait()
                    except queue.Empty:
                        break
            self._cancel_nav_goal()
            self._publish_zero(1)
            time.sleep(0.05)
            with self._lock:
                self._stop_event.clear()
                self._paused = False
                self._resume_event.set()
            self._cancel_nav_goal()

        job = Job(plan=result, text=str(contract.get("_source_text", "")))
        self._jobs.put(job)
        self.get_logger().info(
            f"queued {len(result.steps)} step(s) from {job.text!r}: "
            f"{[step.skill for step in result.steps]}"
        )

    def _on_scan(self, msg: LaserScan) -> None:
        self._last_scan = msg
        best: float | None = None
        for value in msg.ranges:
            try:
                distance = float(value)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(distance) or distance <= 0.0:
                continue
            if best is None or distance < best:
                best = distance
        self._scan_min_range = best
        if best is not None and (self._step_min_clearance is None or best < self._step_min_clearance):
            self._step_min_clearance = best

    def _on_odom(self, msg: Odometry) -> None:
        self._last_odom = msg
        self._last_odom_monotonic = time.monotonic()

    def _on_amcl(self, msg: PoseWithCovarianceStamped) -> None:
        self._last_amcl = msg
        self._last_amcl_monotonic = time.monotonic()

    def _on_map(self, _msg: OccupancyGrid) -> None:
        self._map_seen = True

    # --------------------------------------------------------------- helpers
    def _planning_context(self) -> dict[str, Any]:
        scan = self._last_scan
        clearance = None
        if scan is not None and not self._stop_event.is_set():
            clearance = motion.front_min_range(
                scan.ranges, scan.angle_min, scan.angle_increment, 20.0
            )
        return {
            "odometry": self._last_odom is not None,
            "lidar": scan is not None,
            "map_loaded": self._map_seen,
            "localized": self._map_pose_available(),
            "clearance_m": clearance,
            "rear_clearance_m": (
                motion.rear_min_range(scan.ranges, scan.angle_min, scan.angle_increment, 20.0)
                if scan is not None
                else None
            ),
            "battery_pct": 100.0,
        }

    def _pose(self, frame: str = "map") -> tuple[float, float, float] | None:
        """Pose used by the skills.

        The map frame is defined with its origin at the spawn pose and the
        Gazebo differential-drive odometry is exact while the robot does not
        slip. After the navigation fix the robot no longer touches walls, so
        ``odom`` is the trusted pose (this is also what the site generator
        assumes). ``pose_source=localized`` switches to the AMCL/TF correction
        for a real deployment; ``auto`` prefers it and falls back to odometry.
        """
        if frame == "odom":
            return self._odom_pose()
        if frame != "map":
            return None
        if self._pose_source == "localized":
            localized = self._localized_pose()
            return localized if localized is not None else self._odom_pose()
        if self._pose_source == "auto":
            localized = self._localized_pose()
            if localized is not None:
                return localized
        return self._odom_pose()

    def _odom_pose(self) -> tuple[float, float, float] | None:
        if self._last_odom is not None:
            message = self._last_odom.pose.pose
            return (
                message.position.x,
                message.position.y,
                motion.yaw_from_quaternion(
                    message.orientation.x,
                    message.orientation.y,
                    message.orientation.z,
                    message.orientation.w,
                ),
            )
        return self._tf_pose("odom", "base_footprint")

    def _map_pose_available(self) -> bool:
        """True when a pose in the map frame can actually be produced.

        ``pose_source=odom`` is the simulation default and treats wheel
        odometry as a map pose (the map origin is the spawn pose).
        ``pose_source=localized`` must not silently fall back to odometry when
        the AMCL/TF correction is gone: the affordance check uses this answer.
        """
        if self._pose_source == "localized":
            return self._localized_pose() is not None
        if self._pose_source == "auto" and self._localized_pose() is not None:
            return True
        return self._odom_pose() is not None

    def _localized_pose(self) -> tuple[float, float, float] | None:
        localized = self._tf_pose("map", "base_footprint")
        if localized is not None:
            return localized
        if (
            self._last_amcl is not None
            and time.monotonic() - self._last_amcl_monotonic < 2.0
        ):
            message = self._last_amcl.pose.pose
            return (
                message.position.x,
                message.position.y,
                motion.yaw_from_quaternion(
                    message.orientation.x,
                    message.orientation.y,
                    message.orientation.z,
                    message.orientation.w,
                ),
            )
        return None

    def _tf_pose(self, source: str, target: str) -> tuple[float, float, float] | None:
        try:
            transform = self._tf_buffer.lookup_transform(source, target, Time())
        except Exception:  # noqa: BLE001 - TF is optional at startup
            if not self._tf_warned:
                self._tf_warned = True
                self.get_logger().info(
                    f"TF {source}->{target} not available yet; using AMCL/odometry"
                )
            return None
        translation = transform.transform.translation
        rotation = transform.transform.rotation
        return (
            translation.x,
            translation.y,
            motion.yaw_from_quaternion(
                rotation.x, rotation.y, rotation.z, rotation.w
            ),
        )

    def _publish_route(self, points: list[tuple[float, float]]) -> None:
        """Publish the planned A* route so RViz can draw the line."""
        self._last_route = list(points)
        message = Path()
        message.header.frame_id = "map"
        message.header.stamp = self.get_clock().now().to_msg()
        for x, y in points:
            pose = PoseStamped()
            pose.header = message.header
            pose.pose.position.x = float(x)
            pose.pose.position.y = float(y)
            pose.pose.orientation.w = 1.0
            message.poses.append(pose)
        self.route_pub.publish(message)
        self.path_view_pub.publish(message)

    def _publish_zero(self, burst: int = 1) -> None:
        for _ in range(max(0, burst)):
            self.cmd_pub.publish(self._twist(0.0, 0.0))
            time.sleep(0.01)

    def _twist(self, linear: float, angular: float) -> TwistStamped:
        message = TwistStamped()
        # Zero stamp = latest; the task manager runs on wall time and does not
        # subscribe to the 250 Hz simulation clock.
        message.header.frame_id = "base_footprint"
        message.twist.linear.x = float(linear)
        message.twist.angular.z = float(angular)
        return message

    def _control_tick(self) -> None:
        # Watchdog: when the worker is not driving, keep publishing zero so a
        # lost Nav2 controller cannot leave a stale command.
        with self._lock:
            active = self._current_step is not None and self._active_skill not in (
                "idle",
                "stopped",
                "paused",
            )
        if not active:
            self.cmd_pub.publish(self._twist(0.0, 0.0))

    def _publish_status(self) -> None:
        odom_pose = self._odom_pose()
        localized_pose = self._localized_pose()
        pose = self._pose("map")
        pose_frame = "map" if pose is not None else "odom"
        scan = self._last_scan
        clearance = None
        if scan is not None:
            clearance = motion.front_min_range(
                scan.ranges, scan.angle_min, scan.angle_increment
            )

        def as_dict(value):
            if value is None:
                return None
            return {"x": value[0], "y": value[1], "yaw": value[2]}

        with self._lock:
            payload = {
                "stamp": time.time(),
                "active_skill": self._active_skill,
                "paused": self._paused,
                "queued_jobs": self._jobs.qsize(),
                "pose": (
                    {"frame": pose_frame, **as_dict(pose)} if pose else None
                ),
                "odom_pose": as_dict(odom_pose),
                "localized_pose": as_dict(localized_pose),
                "nearest": (
                    self.site.nearest(pose[0], pose[1]).name if pose and self.site.waypoints else None
                ),
                "clearance_m": clearance,
                "min_clearance_m": self._scan_min_range,
                "dynamic_obstacles": [
                    {"x": round(item.x, 2), "y": round(item.y, 2), "radius": round(item.radius, 2)}
                    for item in self._obstacle_memory.snapshot()
                ],
                "map_seen": self._map_seen,
                "localized": self._map_pose_available(),
                "pose_source": self._pose_source,
                "battery_pct": 100.0,
                "stop_latency_ms": self._stop_latency_ms,
                "stop_count": self._stop_count,
                "last_result": self._last_result,
            }
        self.status_pub.publish(String(data=json.dumps(payload, ensure_ascii=False)))
        # Republish the last route at 1 Hz so RViz opened after the plan still
        # receives it (the Path display is not always transient-local).
        self._publish_route(self._last_route)

    def _emit_error(self, error: str) -> None:
        self.get_logger().error(error)
        self._last_result = {"status": "error", "error": error, "stamp": time.time()}
        self.result_pub.publish(String(data=json.dumps(self._last_result, ensure_ascii=False)))
        self.status_pub.publish(
            String(data=json.dumps({"event": "error", "error": error}, ensure_ascii=False))
        )

    def _publish_result(self, payload: dict[str, Any]) -> None:
        payload.setdefault("stamp", time.time())
        self._last_result = payload
        status = payload.get("status")
        if status in ("ok", "stopped", "paused", "resumed"):
            self.get_logger().info(
                f"{payload.get('skill', '')} -> {status}: {payload.get('detail', '')}"
            )
        self.result_pub.publish(String(data=json.dumps(payload, ensure_ascii=False, default=str)))

    # ----------------------------------------------------------------- worker
    def _worker_loop(self) -> None:
        while not self._shutdown.is_set():
            try:
                job = self._jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            with self._lock:
                self._current_job = job
                self._stop_event.clear()
                self._paused = False
            self._publish_route([])
            # A new order starts from a fresh obstacle picture: a chair that
            # was in the way before may be gone, and the LiDAR will report it
            # again if it is still there.
            self._obstacle_memory.clear()
            self.get_logger().info(f"executing plan with {len(job.plan.steps)} step(s)")
            for index, step in enumerate(job.plan.steps):
                if self._stop_event.is_set():
                    break
                with self._lock:
                    self._current_step = step
                    self._current_index = index
                    self._active_skill = step.skill
                    self._step_min_clearance = None
                self.get_logger().info(f"step {index + 1}/{len(job.plan.steps)}: {step.skill}")
                result = self._execute_with_pause(step)
                closest = self._step_min_clearance
                if closest is not None and closest < 0.14:
                    self.get_logger().warning(
                        f"step {step.skill}: LiDAR reported {closest:.2f} m clearance "
                        "(contact-level)"
                    )
                self._publish_result(
                    {
                        "status": result.status,
                        "skill": step.skill,
                        "detail": result.detail,
                        "error": result.error,
                        "step": index,
                        "of": len(job.plan.steps),
                        "min_clearance_m": (
                            round(closest, 3) if closest is not None else None
                        ),
                    }
                )
                if not result.ok and result.status != "paused":
                    self.get_logger().warning(
                        f"step {step.skill} {result.status}: {result.error or result.detail}"
                    )
                    break
            with self._lock:
                self._current_job = None
                self._current_step = None
                self._current_index = 0
                if self._paused_job is None:
                    self._paused = False
                    self._active_skill = "idle"
                else:
                    self._active_skill = "paused"
            self._publish_zero(2)

    def _execute_with_pause(self, step: Step) -> SkillResult:
        if self._stop_event.is_set():
            return SkillResult(False, "stopped", "stopped before step")
        if self._paused:
            return SkillResult(False, "paused", "paused before step")
        return self._execute(step)

    def _execute(self, step: Step) -> SkillResult:
        handlers = {
            "MOVE_DISTANCE": self._skill_move_distance,
            "ROTATE": self._skill_rotate,
            "RETREAT": self._skill_retreat,
            "MOVE_UNTIL": self._skill_move_until,
            "TURN_UNTIL": self._skill_turn_until,
            "GOTO": self._skill_goto,
            "APPROACH": self._skill_approach,
            "RETURN_HOME": self._skill_goto,
            "SPIN": self._skill_spin,
            "PATROL": self._skill_patrol,
            "PAUSE": self._skill_pause,
            "RESUME": self._skill_resume,
            "STOP": self._skill_stop,
            "STATUS": self._skill_status,
        }
        handler = handlers.get(step.skill)
        if handler is None:
            return SkillResult(False, "error", error=f"no handler for {step.skill}")
        try:
            return handler(step.params, step.mods)
        except Exception as exc:  # noqa: BLE001 - report, never crash the worker
            self.get_logger().exception(f"skill {step.skill} crashed")
            return SkillResult(False, "error", error=str(exc))

    # --------------------------------------------------------------- drawings
    def _sleep_controlled(self, duration: float) -> bool:
        """Sleep while remaining responsive to STOP. False means stopped."""
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            if self._stop_event.is_set():
                return False
            if self._paused:
                return False
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        return True

    def _skill_pause(self, _params: dict[str, Any], _mods: list[str]) -> SkillResult:
        with self._lock:
            self._paused = True
        self._cancel_nav_goal()
        self._publish_zero(3)
        self.get_logger().info("PAUSE: motion cancelled, waiting for RESUME")
        return SkillResult(True, "paused", "paused; waiting for RESUME")

    def _skill_resume(self, _params: dict[str, Any], _mods: list[str]) -> SkillResult:
        with self._lock:
            self._paused = False
        self._resume_event.set()
        self._publish_zero(1)
        return SkillResult(True, "resumed", "resumed")

    def _skill_stop(self, _params: dict[str, Any], _mods: list[str]) -> SkillResult:
        self._on_stop(Empty())
        return SkillResult(True, "stopped", "stop executed")

    def _skill_status(self, _params: dict[str, Any], _mods: list[str]) -> SkillResult:
        self._publish_status()
        pose = self._pose("map") or self._pose("odom")
        nearest = self.site.nearest(pose[0], pose[1]).name if pose else None
        detail = (
            f"pose=({pose[0]:.2f}, {pose[1]:.2f}, {pose[2]:.2f}) nearest={nearest}"
            if pose
            else "pose unknown"
        )
        return SkillResult(True, "ok", detail)

    def _skill_move_distance(self, params: dict[str, Any], mods: list[str]) -> SkillResult:
        distance = float(params["distance_m"])
        direction = params.get("direction", "forward")
        sign = 1.0 if direction == "forward" else -1.0
        speed = motion.linear_speed(mods)
        start_pose = self._pose("odom")
        if start_pose is None:
            return SkillResult(False, "error", error="odometry unavailable")
        start_x, start_y, start_yaw = start_pose
        traveled = 0.0
        last = time.monotonic()
        rate = 1.0 / max(self._control_hz, 1.0)
        while traveled < distance:
            if self._stop_event.is_set():
                self._publish_zero(1)
                return SkillResult(False, "stopped", "stopped")
            if self._paused:
                self._publish_zero(1)
                return SkillResult(False, "paused", "paused")
            pose = self._pose("odom")
            if pose is None:
                self._publish_zero(1)
                return SkillResult(False, "error", error="odometry lost")
            traveled = math.hypot(pose[0] - start_x, pose[1] - start_y)
            yaw_error = motion.angle_error(start_yaw, pose[2])
            angular = max(-0.4, min(0.4, 1.2 * yaw_error))
            remaining = distance - traveled
            linear = sign * min(speed, max(0.03, remaining * 2.0))
            if direction == "backward":
                angular = -angular
            self.cmd_pub.publish(self._twist(linear, angular))
            now = time.monotonic()
            self._sleep_controlled(max(0.0, rate - (now - last)))
            last = now
        self._publish_zero(2)
        return SkillResult(True, "ok", f"moved {traveled:.2f} m ({direction})")

    def _skill_retreat(self, params: dict[str, Any], mods: list[str]) -> SkillResult:
        return self._skill_move_distance(
            {"distance_m": params["distance_m"], "direction": "backward"}, mods
        )

    def _skill_spin(self, params: dict[str, Any], mods: list[str]) -> SkillResult:
        turns = float(params.get("turns", 1.0))
        target = abs(turns) * 2.0 * math.pi
        sign = 1.0 if turns >= 0 else -1.0
        speed = min(1.5, max(0.5, motion.angular_speed(mods)))
        pose = self._pose("odom")
        if pose is None:
            return SkillResult(False, "error", error="odometry unavailable")
        last_yaw = pose[2]
        rotated = 0.0
        rate = 1.0 / max(self._control_hz, 1.0)
        while rotated < target - 0.01:
            if self._stop_event.is_set():
                self._publish_zero(1)
                return SkillResult(False, "stopped", "stopped")
            if self._paused:
                self._publish_zero(1)
                return SkillResult(False, "paused", "paused")
            pose = self._pose("odom")
            if pose is None:
                self._publish_zero(1)
                return SkillResult(False, "error", error="odometry lost")
            rotated += abs(motion.wrap_angle(pose[2] - last_yaw))
            last_yaw = pose[2]
            self.cmd_pub.publish(self._twist(0.0, sign * speed))
            self._sleep_controlled(rate)
        self._publish_zero(2)
        return SkillResult(True, "ok", f"spun {turns:g} turns ({math.degrees(rotated):.0f} deg)")

    def _skill_rotate(self, params: dict[str, Any], mods: list[str]) -> SkillResult:
        angle = math.radians(float(params["angle_deg"]))
        sign = 1.0 if angle >= 0 else -1.0
        target = abs(angle)
        speed = motion.angular_speed(mods)
        pose = self._pose("odom")
        if pose is None:
            return SkillResult(False, "error", error="odometry unavailable")
        last_yaw = pose[2]
        rotated = 0.0
        rate = 1.0 / max(self._control_hz, 1.0)
        last = time.monotonic()
        while rotated < target - 0.01:
            if self._stop_event.is_set():
                self._publish_zero(1)
                return SkillResult(False, "stopped", "stopped")
            if self._paused:
                self._publish_zero(1)
                return SkillResult(False, "paused", "paused")
            pose = self._pose("odom")
            if pose is None:
                self._publish_zero(1)
                return SkillResult(False, "error", error="odometry lost")
            delta = motion.wrap_angle(pose[2] - last_yaw)
            rotated += abs(delta)
            last_yaw = pose[2]
            remaining = target - rotated
            angular = sign * min(speed, max(0.15, remaining * 3.0))
            self.cmd_pub.publish(self._twist(0.0, angular))
            now = time.monotonic()
            self._sleep_controlled(max(0.0, rate - (now - last)))
            last = now
        self._publish_zero(2)
        return SkillResult(True, "ok", f"rotated {math.degrees(rotated):.1f} deg")

    def _skill_move_until(self, params: dict[str, Any], mods: list[str]) -> SkillResult:
        mode = params.get("mode", "obstacle")
        threshold = 0.30 if mode != "wall" else 0.35
        speed = min(0.12, motion.linear_speed(mods))
        target_pose = params.get("target_pose") or {}
        target = (
            (float(target_pose["x"]), float(target_pose["y"]))
            if mode == "place" and "x" in target_pose and "y" in target_pose
            else None
        )
        pose_frame = "map" if target is not None else "odom"
        start = self._pose(pose_frame)
        if start is None:
            return SkillResult(False, "error", error=f"{pose_frame} pose unavailable")
        rate = 1.0 / max(self._control_hz, 1.0)
        distance = 0.0
        while distance < float(params.get("max_distance_m", 5.0)):
            if self._stop_event.is_set():
                self._publish_zero(1)
                return SkillResult(False, "stopped", "stopped")
            if self._paused:
                self._publish_zero(1)
                return SkillResult(False, "paused", "paused")
            scan = self._last_scan
            if scan is None:
                self._publish_zero(1)
                return SkillResult(False, "error", error="laser scan unavailable")
            clearance = motion.front_min_range(
                scan.ranges, scan.angle_min, scan.angle_increment, 25.0
            )
            if clearance is not None and clearance <= threshold:
                self._publish_zero(2)
                return SkillResult(
                    True, "ok", f"obstacle at {clearance:.2f} m after {distance:.2f} m"
                )
            pose = self._pose(pose_frame)
            if pose is None:
                self._publish_zero(1)
                return SkillResult(False, "error", error=f"{pose_frame} pose lost")
            distance = math.hypot(pose[0] - start[0], pose[1] - start[1])
            if target is not None:
                to_target = math.hypot(target[0] - pose[0], target[1] - pose[1])
                if to_target <= 0.35:
                    self._publish_zero(2)
                    name = target_pose.get("name") or "place"
                    return SkillResult(
                        True, "ok", f"reached {name} at {to_target:.2f} m"
                    )
                # Face the place before advancing: MOVE_UNTIL is forward-only.
                error = motion.angle_error(
                    motion.heading_to(pose[0], pose[1], target[0], target[1]), pose[2]
                )
                if abs(error) > 0.35:
                    angular = math.copysign(min(0.6, max(0.25, abs(error))), error)
                    self.cmd_pub.publish(self._twist(0.0, angular))
                    self._sleep_controlled(rate)
                    continue
            self.cmd_pub.publish(self._twist(speed, 0.0))
            self._sleep_controlled(rate)
        self._publish_zero(2)
        return SkillResult(True, "ok", f"max distance {distance:.2f} m reached")

    def _skill_turn_until(self, params: dict[str, Any], mods: list[str]) -> SkillResult:
        mode = params.get("mode")
        pose_frame = "odom"
        if mode == "heading":
            target_yaw = float(params["heading_rad"])
        else:
            pose_frame = "map"
            target_pose = params.get("target_pose") or {}
            pose = self._pose(pose_frame)
            if pose is None:
                return SkillResult(False, "error", error="localization unavailable")
            target_yaw = motion.heading_to(pose[0], pose[1], target_pose["x"], target_pose["y"])
        speed = motion.angular_speed(mods)
        rate = 1.0 / max(self._control_hz, 1.0)
        for _ in range(int(15.0 / rate)):
            if self._stop_event.is_set():
                self._publish_zero(1)
                return SkillResult(False, "stopped", "stopped")
            if self._paused:
                self._publish_zero(1)
                return SkillResult(False, "paused", "paused")
            # The map bearing was fixed at the start so a 1 Hz AMCL update does
            # not make the loop oscillate; the pose frame matches the bearing.
            pose = self._pose(pose_frame)
            if pose is None:
                self._publish_zero(1)
                return SkillResult(False, "error", error=f"{pose_frame} pose unavailable")
            error = motion.angle_error(target_yaw, pose[2])
            if abs(error) < 0.03:
                self._publish_zero(2)
                return SkillResult(True, "ok", f"aligned to {math.degrees(target_yaw):.1f} deg")
            angular = max(-speed, min(speed, 1.5 * error))
            angular = math.copysign(max(0.18, abs(angular)), angular)
            self.cmd_pub.publish(self._twist(0.0, angular))
            self._sleep_controlled(rate)
        self._publish_zero(2)
        return SkillResult(False, "timeout", error="turn_until did not converge")

    # -------------------------------------------------------------- navigation
    def _cancel_nav_goal(self) -> None:
        handle = None
        with self._goal_handle_lock:
            handle = self._nav_goal_handle
            self._nav_goal_handle = None
        if handle is None:
            return
        try:
            handle.cancel_goal_async()
        except Exception:  # noqa: BLE001 - best effort cancellation
            pass

    def _navigate(self, target: dict[str, Any], timeout: float | None = None) -> SkillResult:
        """Plan on the map from the live pose; Nav2 is the fallback."""
        if self._stop_event.is_set():
            return SkillResult(False, "stopped", "stopped")
        if self._paused:
            return SkillResult(False, "paused", "paused")
        routed = self._navigate_route(target, timeout)
        if routed is not None:
            return routed
        self._publish_route([])
        return self._navigate_nav2(target, timeout)

    def _navigate_route(
        self, target: dict[str, Any], timeout: float | None = None
    ) -> SkillResult | None:
        """A* route + LiDAR-aware follower. None means "let Nav2 try"."""
        if self._grid is None:
            return None
        name = str(target.get("name", "goal"))
        goal_xy = (float(target["x"]), float(target["y"]))
        deadline = time.monotonic() + (
            timeout if timeout is not None else self._route_timeout
        )
        reasons: list[str] = []
        for attempt in range(1, self._route_attempts + 1):
            pose = self._pose("map")
            if pose is None:
                return None
            if self._check_pose_divergence(pose):
                self._publish_zero(2)
                return SkillResult(
                    False,
                    "failed",
                    error=(
                        f"AMCL/TF and odometry diverge by more than "
                        f"{self._max_pose_divergence:.2f} m; navigation stopped"
                    ),
                )
            self._obstacle_memory.prune()
            dynamic = (
                self._obstacle_memory.circles() if self._dynamic_obstacles else ()
            )
            plan = None
            used_clearance = self._route_clearance
            for clearance in range(self._route_clearance, 2, -1):
                plan = plan_route(
                    self._grid,
                    (pose[0], pose[1]),
                    goal_xy,
                    clearance_cells=clearance,
                    spacing=self._route_spacing,
                    soft_clearance_cells=self._route_soft_clearance,
                    soft_cost_weight=self._route_soft_weight,
                    min_clearance_m=self._route_min_clearance,
                    dynamic_obstacles=dynamic,
                )
                if plan is not None:
                    used_clearance = clearance
                    break
            if plan is None:
                reasons.append(
                    f"no A* route from ({pose[0]:.2f}, {pose[1]:.2f})"
                    + (
                        f" around {len(dynamic)} dynamic obstacle(s)"
                        if dynamic
                        else ""
                    )
                )
                break
            if plan.start_adjusted or plan.goal_adjusted:
                self.get_logger().info(
                    f"route {name}: snapped start ({pose[0]:.2f}, {pose[1]:.2f})"
                    f"->({plan.start[0]:.2f}, {plan.start[1]:.2f}), "
                    f"goal ({goal_xy[0]:.2f}, {goal_xy[1]:.2f})"
                    f"->({plan.goal[0]:.2f}, {plan.goal[1]:.2f})"
                )
            if used_clearance < self._route_clearance:
                self.get_logger().warning(
                    f"route {name}: reduced clearance to {used_clearance} cells "
                    f"({used_clearance * self._grid.resolution:.2f} m)"
                )
            if plan.min_clearance_m < self._route_min_clearance:
                self.get_logger().warning(
                    f"route {name}: minimum continuous clearance "
                    f"{plan.min_clearance_m:.2f} m is below the "
                    f"{self._route_min_clearance:.2f} m target"
                )
            self.get_logger().info(
                f"route {name}: {len(plan.points)} points, {plan.length():.2f} m, "
                f"min clearance {plan.min_clearance_m:.2f} m, "
                f"from ({pose[0]:.2f}, {pose[1]:.2f}) "
                f"(attempt {attempt}/{self._route_attempts}, "
                f"A* on {self._grid_name}"
                + (
                    f", avoiding {len(dynamic)} dynamic obstacle(s)"
                    if dynamic
                    else ""
                )
                + ")"
            )
            self._publish_route(plan.points)
            follower = PathFollower(
                _RouteRobot(self), FollowParams(linear_speed=self._route_speed)
            )
            status, reason = follower.follow(
                plan.points,
                deadline=deadline,
                goal_yaw=float(target.get("yaw", 0.0)),
            )
            if status == "ok":
                self._publish_zero(2)
                reached = self._pose("map")
                detail = (
                    f"from ({pose[0]:.2f}, {pose[1]:.2f}) to "
                    f"({reached[0]:.2f}, {reached[1]:.2f}) via A* route"
                    if reached
                    else f"reached {name} via A* route"
                )
                return SkillResult(True, "ok", detail)
            if status in ("stopped", "paused"):
                self._publish_zero(1)
                return SkillResult(False, status, reason)
            reasons.append(reason)
            # A LiDAR-only obstacle is not in the map: remember where it was
            # so the next attempt plans around it instead of repeating the same
            # collision course. The follower reports the range after backing
            # up, so use the pose it recorded *before* the backup; the hit
            # point is then checked against the static map, because a wall at
            # a corner is already handled by A* and must not become a phantom
            # dynamic disc that traps the robot.
            blocked_distance = parse_blocked_distance(reason)
            block = getattr(follower, "last_block", None)
            if block is not None:
                hit_pose, blocked_distance = block
            else:
                hit_pose = self._pose("map") or pose
            known_wall = self._grid is not None and blocked_distance is not None and hit_is_known_wall(
                self._grid, hit_pose, blocked_distance
            )
            if (
                blocked_distance is not None
                and self._dynamic_obstacles
                and not known_wall
            ):
                hit = self._obstacle_memory.add_from_hit(
                    hit_pose,
                    blocked_distance,
                    object_radius_m=self._dynamic_object_radius,
                    safety_margin_m=self._dynamic_safety_margin,
                )
                self.get_logger().warning(
                    f"dynamic obstacle at ({hit.x:.2f}, {hit.y:.2f}) "
                    f"r={hit.radius:.2f} m from a {blocked_distance:.2f} m LiDAR "
                    f"hit; replanning ({len(self._obstacle_memory)} remembered)"
                )
            elif blocked_distance is not None:
                self.get_logger().info(
                    f"LiDAR hit at {blocked_distance:.2f} m is static geometry "
                    f"already in {self._grid_name}; no dynamic obstacle added"
                )
            self.get_logger().warning(
                f"A* route to {name} attempt {attempt} failed ({reason})"
            )
            self._publish_zero(1)
            if attempt < self._route_attempts:
                time.sleep(0.3)
        self.get_logger().warning(
            f"A* route to {name} failed ({'; '.join(reasons) or 'unknown'}); trying Nav2"
        )
        return None

    def _check_pose_divergence(self, _map_pose: tuple[float, float, float]) -> bool:
        """Report (and in ``localized`` mode stop) a lost AMCL/TF correction."""
        odom = self._odom_pose()
        localized = self._localized_pose()
        if odom is None or localized is None:
            return False
        distance = math.hypot(localized[0] - odom[0], localized[1] - odom[1])
        if distance > self._max_pose_divergence:
            if not self._divergence_warned:
                self._divergence_warned = True
                self.get_logger().warning(
                    f"AMCL/TF pose differs from odometry by {distance:.2f} m "
                    f"(map origin is the spawn pose; using {self._pose_source}); "
                    "the lidar may be seeing props absent from the wall map"
                )
            return self._pose_source == "localized"
        if self._divergence_warned:
            self._divergence_warned = False
            self.get_logger().info("AMCL/TF and odometry agree again")
        return False

    def _navigate_nav2(
        self, target: dict[str, Any], timeout: float | None = None
    ) -> SkillResult:
        if self._stop_event.is_set():
            return SkillResult(False, "stopped", "stopped")
        if self._paused:
            return SkillResult(False, "paused", "paused")
        if not self.nav_client.wait_for_server(timeout_sec=3.0):
            return SkillResult(
                False, "error", error="Nav2 action server navigate_to_pose unavailable"
            )
        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = "map"
        # Zero stamp asks Nav2/TF for the latest transform.
        goal.pose.pose.position.x = float(target["x"])
        goal.pose.pose.position.y = float(target["y"])
        goal.pose.pose.orientation.z = math.sin(float(target.get("yaw", 0.0)) / 2.0)
        goal.pose.pose.orientation.w = math.cos(float(target.get("yaw", 0.0)) / 2.0)

        # Nav2 can expose the action server a few seconds before bt_navigator is
        # active. Retry a rejected goal instead of failing the command.
        attempts = 0
        while True:
            attempts += 1
            done = threading.Event()
            result_holder: dict[str, Any] = {}

            def on_result(future) -> None:
                try:
                    result_holder["result"] = future.result()
                except Exception as exc:  # noqa: BLE001
                    result_holder["error"] = str(exc)
                done.set()

            def on_send(future) -> None:
                try:
                    response = future.result()
                except Exception as exc:  # noqa: BLE001
                    result_holder["error"] = str(exc)
                    done.set()
                    return
                if not response.accepted:
                    result_holder["rejected"] = True
                    done.set()
                    return
                with self._goal_handle_lock:
                    self._nav_goal_handle = response
                response.get_result_async().add_done_callback(on_result)

            send_future = self.nav_client.send_goal_async(goal)
            send_future.add_done_callback(on_send)
            deadline = time.monotonic() + (timeout if timeout is not None else self._goal_timeout)
            while not done.is_set():
                if self._stop_event.is_set():
                    self._cancel_nav_goal()
                    self._publish_zero(2)
                    return SkillResult(False, "stopped", "navigation stopped")
                if self._paused:
                    self._cancel_nav_goal()
                    self._publish_zero(2)
                    return SkillResult(False, "paused", "navigation paused")
                if time.monotonic() > deadline:
                    self._cancel_nav_goal()
                    self._publish_zero(2)
                    return SkillResult(False, "timeout", error="navigation timeout")
                done.wait(0.05)

            if self._paused and not self._stop_event.is_set():
                self._cancel_nav_goal()
                self._publish_zero(2)
                return SkillResult(False, "paused", "navigation paused")
            if result_holder.get("rejected") and attempts < 15:
                self.get_logger().warning(
                    f"Nav2 not active yet; retrying goal to {target.get('name')} ({attempts})"
                )
                time.sleep(0.5)
                continue
            break

        with self._goal_handle_lock:
            self._nav_goal_handle = None
        if "error" in result_holder:
            return SkillResult(False, "error", error=result_holder["error"])
        wrapped = result_holder.get("result")
        status = getattr(wrapped, "status", None)
        if status == 4:  # STATUS_SUCCEEDED
            pose = self._pose("map")
            detail = (
                f"reached {target.get('name', 'goal')} "
                f"({pose[0]:.2f}, {pose[1]:.2f})"
                if pose
                else f"reached {target.get('name', 'goal')}"
            )
            return SkillResult(True, "ok", detail)
        return SkillResult(False, "failed", error=f"Nav2 result status {status}")

    def _skill_goto(self, params: dict[str, Any], _mods: list[str]) -> SkillResult:
        return self._navigate(params["target"])

    def _skill_approach(self, params: dict[str, Any], _mods: list[str]) -> SkillResult:
        return self._navigate(params["target"])

    def _skill_patrol(self, params: dict[str, Any], _mods: list[str]) -> SkillResult:
        targets = params["targets"]
        repetitions = int(params.get("repetitions", 1))
        completed = 0
        for _ in range(repetitions):
            for target in targets:
                result = self._navigate(target)
                if not result.ok:
                    return result
                completed += 1
        return SkillResult(True, "ok", f"patrol visited {completed} waypoints")


def main(args=None) -> None:
    rclpy.init(args=args)
    node = None
    try:
        node = TaskManager()
        # A single-threaded executor is enough: the blocking skill loop lives
        # in its own worker thread. Four executor threads spent a full core
        # polling the 250 Hz simulation clock.
        try:
            rclpy.spin(node)
        finally:
            node._shutdown.set()
    except KeyboardInterrupt:
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
