"""Throttle the 1 kHz Gazebo /clock for Python nodes.

Nav2 is C++ and handles the raw clock. Python nodes (task manager, map route)
spend most of their CPU processing ~1000 clock messages per second, so they
subscribe to this 50 Hz view instead. Time stays simulation time; only the
update rate changes.
"""

from __future__ import annotations

import time

import rclpy
from rclpy.node import Node
from rosgraph_msgs.msg import Clock


class ClockThrottle(Node):
    def __init__(self) -> None:
        super().__init__("clock_throttle")
        self.declare_parameter("period_s", 0.02)
        self._period = float(self.get_parameter("period_s").value)
        self._last = 0.0
        self.pub = self.create_publisher(Clock, "/clock_throttled", 10)
        self.create_subscription(Clock, "/clock", self._on_clock, 10)
        self.get_logger().info(f"clock throttle: /clock -> /clock_throttled @ {1/self._period:.0f} Hz")

    def _on_clock(self, msg: Clock) -> None:
        now = time.monotonic()
        if now - self._last < self._period:
            return
        self._last = now
        self.pub.publish(msg)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = ClockThrottle()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
