"""Teach a named waypoint from the current AMCL pose and write it into a site."""

from __future__ import annotations

import argparse
import math
import sys

import rclpy
import yaml
from geometry_msgs.msg import PoseWithCovarianceStamped
from rclpy.node import Node


class Teacher(Node):
    def __init__(self) -> None:
        super().__init__("teach_waypoint")
        self.pose: PoseWithCovarianceStamped | None = None
        self.create_subscription(PoseWithCovarianceStamped, "/amcl_pose", self._on_pose, 10)

    def _on_pose(self, msg: PoseWithCovarianceStamped) -> None:
        self.pose = msg

    def covariance(self) -> tuple[float, float]:
        if self.pose is None:
            return (math.inf, math.inf)
        cov = self.pose.pose.covariance
        return (float(cov[0]), float(cov[7]))


def main(args=None) -> None:
    parser = argparse.ArgumentParser(description="Teach an ARV site waypoint from /amcl_pose")
    parser.add_argument("--site", required=True, help="site YAML to update")
    parser.add_argument("--name", required=True, help="waypoint name (sala, bano_1, ...)")
    parser.add_argument("--aliases", default="", help="comma-separated aliases")
    parser.add_argument("--tolerance-xy", type=float, default=0.20)
    parser.add_argument("--tolerance-yaw", type=float, default=0.30)
    parser.add_argument("--max-covariance", type=float, default=0.05)
    parser.add_argument("--force", action="store_true")
    known, ros_args = parser.parse_known_args(args=args)

    rclpy.init(args=ros_args)
    node = Teacher()
    try:
        while node.pose is None:
            rclpy.spin_once(node, timeout_sec=0.2)
        xx, yy = node.covariance()
        if max(xx, yy) > known.max_covariance and not known.force:
            print(
                f"AMCL has not converged (covariance {xx:.4f}, {yy:.4f} > "
                f"{known.max_covariance}); move the robot with teleop and retry, or use --force",
                file=sys.stderr,
            )
            sys.exit(2)
        pose = node.pose.pose.pose
        yaw = math.atan2(
            2.0 * (pose.orientation.w * pose.orientation.z + pose.orientation.x * pose.orientation.y),
            1.0 - 2.0 * (pose.orientation.y**2 + pose.orientation.z**2),
        )
        import yaml as yaml_module

        with open(known.site, "r", encoding="utf-8") as handle:
            data = yaml_module.safe_load(handle) or {}
        waypoints = data.setdefault("waypoints", {})
        aliases = [item.strip() for item in known.aliases.split(",") if item.strip()]
        entry = waypoints.get(known.name, {})
        entry["pose"] = [round(pose.position.x, 3), round(pose.position.y, 3), round(yaw, 3)]
        entry.setdefault("tolerance", {"xy": known.tolerance_xy, "yaw": known.tolerance_yaw})
        if aliases:
            entry["aliases"] = aliases
        waypoints[known.name] = entry
        with open(known.site, "w", encoding="utf-8") as handle:
            yaml_module.safe_dump(data, handle, sort_keys=False, allow_unicode=True)
        print(
            f"saved {known.name}: pose=[{pose.position.x:.3f}, {pose.position.y:.3f}, {yaw:.3f}] "
            f"covariance=({xx:.4f}, {yy:.4f})"
        )
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
