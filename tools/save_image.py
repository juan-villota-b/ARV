#!/usr/bin/env python3
"""Save the first image from a ROS Image topic as a PPM (no cv_bridge needed)."""

from __future__ import annotations

import sys
from pathlib import Path

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Image


class Saver(Node):
    def __init__(self, topic: str, output: Path) -> None:
        super().__init__("arv_image_saver")
        self.output = output
        self.received = False
        self.create_subscription(Image, topic, self._on_image, 10)
        self.get_logger().info(f"waiting for {topic}")

    def _on_image(self, msg: Image) -> None:
        if self.received:
            return
        encoding = msg.encoding.lower()
        width, height = msg.width, msg.height
        channels = 4 if encoding in ("bgra8", "rgba8") else 3
        row_bytes = width * channels
        # ROS image rows may carry padding (`step` > width * channels); drop it
        # before writing the tightly packed PPM.
        if msg.step and msg.step != row_bytes:
            raw = b"".join(
                bytes(msg.data[row * msg.step : row * msg.step + row_bytes])
                for row in range(height)
            )
        else:
            raw = bytes(msg.data)
        if encoding == "rgb8":
            pixels = raw
        elif encoding in ("bgr8", "8uc3"):
            pixels = bytearray(len(raw))
            pixels[0::3] = raw[2::3]
            pixels[1::3] = raw[1::3]
            pixels[2::3] = raw[0::3]
            pixels = bytes(pixels)
        elif encoding == "bgra8":
            pixels = bytearray()
            for index in range(0, len(raw), 4):
                pixels += raw[index + 2 : index + 3] + raw[index + 1 : index + 2] + raw[index : index + 1]
            pixels = bytes(pixels)
        elif encoding == "rgba8":
            pixels = bytearray()
            for index in range(0, len(raw), 4):
                pixels += raw[index : index + 3]
            pixels = bytes(pixels)
        else:
            self.get_logger().error(f"unsupported encoding {encoding}")
            return
        header = f"P6\n{width} {height}\n255\n".encode("ascii")
        self.output.write_bytes(header + pixels)
        self.received = True
        self.get_logger().info(f"saved {self.output} ({width}x{height}, {encoding})")
        rclpy.shutdown()


def main() -> None:
    topic = sys.argv[1] if len(sys.argv) > 1 else "/preview"
    output = Path(sys.argv[2] if len(sys.argv) > 2 else "/tmp/opencode/arv/preview.ppm")
    rclpy.init()
    node = Saver(topic, output)
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()


if __name__ == "__main__":
    main()
