#!/usr/bin/env python3
"""Send one PATROL contract for every named place of a site.

The task manager already knows how to execute PATROL (A* route per place).
This tool is the bridge between the explored site and the "recorrer toda la
casa" step: it loads the YAML written by the labelling GUI, publishes the
contract and waits for the final skill result.

Usage:
  source /opt/ros/lyrical/setup.bash
  source install/setup.bash
  python3 tools/patrol_site.py --site sites/site_casa_nombres.yaml --repetitions 1
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))

from arv_core.site import Site  # noqa: E402


def contract_preview(site_path: str, repetitions: int) -> dict:
    site = Site.load(site_path)
    places = [name for name in site.known_places() if name != "home"]
    if not places:
        raise SystemExit(f"{site_path}: no named places to patrol")
    repetitions = max(1, min(5, int(repetitions)))
    return {
        "contract_version": "1.1.0",
        "status": "accepted",
        "noul": 1.0,
        "n_cmds": 1,
        "relation": None,
        "commands": [
            {
                "skill": "PATROL",
                "place": None,
                "places": places,
                "distance_m": None,
                "angle_deg": None,
                "direction": None,
                "standoff_m": None,
                "magnitude": None,
                "condition": "none",
                "target": None,
                "heading": None,
                "repetitions": repetitions,
                "mods": [],
                "conf": 1.0,
            }
        ],
        "_source_text": f"patrol {site.name} {repetitions}x",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, help="site YAML with the named waypoints")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--dry-run", action="store_true", help="print the contract and exit")
    args = parser.parse_args()

    if args.dry_run:
        print(json.dumps(contract_preview(args.site, args.repetitions), indent=2, ensure_ascii=False))
        return

    import rclpy
    from rclpy.node import Node
    from std_msgs.msg import String

    contract = contract_preview(args.site, args.repetitions)

    rclpy.init()
    node = Node("arv_patrol")
    publisher = node.create_publisher(String, "/arv/contract", 10)
    result: dict | None = None

    def on_result(message: String) -> None:
        nonlocal result
        try:
            payload = json.loads(message.data)
        except json.JSONDecodeError:
            return
        if payload.get("skill") == "PATROL":
            result = payload

    node.create_subscription(String, "/arv/skill_result", on_result, 10)
    # Give the subscriber a moment before publishing the contract.
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline and node.count_subscribers("/arv/contract") == 0:
        rclpy.spin_once(node, timeout_sec=0.1)
    if node.count_subscribers("/arv/contract") == 0:
        node.get_logger().error("no task_manager subscriber on /arv/contract")
        node.destroy_node()
        rclpy.shutdown()
        raise SystemExit(2)

    publisher.publish(String(data=json.dumps(contract, ensure_ascii=False)))
    node.get_logger().info(f"PATROL queued: {places} x{repetitions}")
    while time.monotonic() < deadline and result is None:
        rclpy.spin_once(node, timeout_sec=0.1)
    node.destroy_node()
    rclpy.shutdown()
    if result is None:
        print("PATROL timeout", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result.get("status") == "ok" else 1)


if __name__ == "__main__":
    main()
