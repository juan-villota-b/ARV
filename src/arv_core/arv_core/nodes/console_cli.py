"""Interactive console: type Spanish orders, see plans, results and status."""

from __future__ import annotations

import argparse
import json
import sys
import threading

import rclpy
from rclpy.node import Node
from std_msgs.msg import String


class Console(Node):
    def __init__(self) -> None:
        super().__init__("arv_console")
        self.text_pub = self.create_publisher(String, "/arv/text", 10)
        self.create_subscription(String, "/arv/status", self._on_status, 10)
        self.create_subscription(String, "/arv/skill_result", self._on_result, 10)
        self.create_subscription(String, "/arv/plan", self._on_plan, 10)
        self.create_subscription(String, "/arv/bridge_status", self._on_bridge, 10)
        self._last_status: dict | None = None
        self._pending_text: str | None = None
        self._ack_event = threading.Event()

    def _on_status(self, msg: String) -> None:
        # The task manager publishes status at 1 Hz. Storing it is useful for
        # /status, but printing it would turn the console into a log stream.
        try:
            self._last_status = json.loads(msg.data)
        except json.JSONDecodeError:
            return

    def print_status(self) -> None:
        data = self._last_status
        if not data:
            print("[status] todavía no llegó ningún estado")
            return
        pose = data.get("pose")
        pose_text = (
            f"({pose['x']:.2f}, {pose['y']:.2f}, {pose['yaw']:.2f})" if pose else "desconocida"
        )
        print(
            f"[status] skill={data.get('active_skill')} nearest={data.get('nearest')} "
            f"pose={pose_text} stopped={data.get('stop_count')}"
        )

    def _on_result(self, msg: String) -> None:
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        sys.stdout.write(
            f"[result] {data.get('skill', data.get('status'))}: "
            f"{data.get('status')} {data.get('detail') or ''} {data.get('error') or ''}\n"
        )
        sys.stdout.flush()

    def _on_bridge(self, msg: String) -> None:
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        if self._pending_text is not None and data.get("text") == self._pending_text:
            self._ack_event.set()

    def _on_plan(self, msg: String) -> None:
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return
        plan = data.get("plan", {})
        if not plan.get("accepted"):
            sys.stdout.write(f"[plan] rejected: {'; '.join(plan.get('errors', []))}\n")
        else:
            skills = [step["skill"] for step in plan.get("steps", [])]
            sys.stdout.write(f"[plan] {len(skills)} step(s): {skills}\n")
        sys.stdout.flush()

    def bridge_ready(self, timeout: float = 4.0) -> bool:
        """True when the ARV bridge is running, not only the Gazebo server."""
        import time

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.count_publishers("/arv/bridge_status") > 0:
                return True
            if self.count_subscribers("/arv/text") > 0:
                return True
            time.sleep(0.1)
        return False

    def send(self, text: str) -> None:
        # One-shot publishes can be lost while DDS endpoints are still
        # matching. Publish, wait for the bridge acknowledgement, and retry
        # only when the message was actually lost.
        import time

        deadline = time.monotonic() + 5.0
        while self.count_subscribers("/arv/text") == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        self._pending_text = text
        acked = False
        for _attempt in range(5):
            self._ack_event.clear()
            self.text_pub.publish(String(data=text))
            if self._ack_event.wait(1.5):
                acked = True
                break
        sys.stdout.write(f"[sent] {text}{'' if acked else ' (no bridge ack)'}\n")
        sys.stdout.flush()


def main(args=None) -> None:
    parser = argparse.ArgumentParser(description="ARV interactive console")
    parser.add_argument("--once", help="send one order and exit")
    parser.add_argument("--wait", type=float, default=0.0, help="seconds to wait for results")
    known, ros_args = parser.parse_known_args(args=args)
    rclpy.init(args=ros_args)
    node = Console()
    spinner = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spinner.start()

    if not node.bridge_ready():
        print("[arv] No encuentro el bridge ARV (/arv/bridge_status).")
        print("[arv] Gazebo solo no ejecuta órdenes; arrancá la demo completa:")
        print("[arv]   bash scripts/arv_demo.sh start msd-040a1411-piso-compacto --gui")
        node.destroy_node()
        rclpy.shutdown()
        return

    if known.once:
        node.send(known.once)
        import time

        time.sleep(known.wait if known.wait > 0 else 2.0)
        node.destroy_node()
        rclpy.shutdown()
        return

    print("ARV — consola interactiva")
    print("Escribí una orden en español. Comandos locales: /status, /help, salir")
    try:
        while True:
            try:
                line = input("arv> ")
            except EOFError:
                print()
                break
            text = line.strip()
            if not text:
                continue
            if text.lower() in ("salir", "exit", "quit"):
                break
            if text.lower() in ("/status", "/estado"):
                node.print_status()
                continue
            if text.lower() in ("/help", "/ayuda", "ayuda"):
                print("  /status   muestra pose, lugar cercano y estado")
                print("  salir     cierra la consola (el robot sigue andando)")
                print("  ejemplo:  ve a la sala")
                continue
            node.send(text)
    except KeyboardInterrupt:
        print()
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
