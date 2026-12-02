"""Pins the costmap topology the navigation and mapping flows depend on.

Navigation must plan on the reference map (static layer only); mapping needs
the live obstacle layer because SLAM's map starts empty. Both variants are
generated, so a generator change that silently drops a layer key must fail
here instead of at runtime inside Nav2.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import yaml

CONF = Path(__file__).resolve().parents[1] / "src" / "arv_bringup" / "config"


def costmap(name: str, namespace: str) -> dict:
    data = yaml.safe_load((CONF / name).read_text(encoding="utf-8"))
    return data[namespace][namespace]["ros__parameters"]


class Nav2CostmapTests(unittest.TestCase):
    def test_navigation_costmap_plans_on_the_static_map(self):
        global_params = costmap("nav2_burger.yaml", "global_costmap")
        self.assertEqual(global_params["plugins"], ["static_layer", "inflation_layer"])
        self.assertNotIn("obstacle_layer", global_params)
        local_params = costmap("nav2_burger.yaml", "local_costmap")
        self.assertIn("voxel_layer", local_params["plugins"])

    def test_mapping_costmap_keeps_a_live_obstacle_layer(self):
        for name in ("nav2_mapping.yaml", "nav2_mapping_odom.yaml"):
            params = costmap(name, "global_costmap")
            self.assertIn("obstacle_layer", params["plugins"], name)
            layer = params["obstacle_layer"]
            self.assertEqual(layer.get("plugin"), "nav2_costmap_2d::ObstacleLayer", name)
            self.assertIn("observation_sources", layer, name)
            self.assertEqual(layer["scan"]["topic"], "scan", name)
            self.assertEqual(layer["scan"]["data_type"], "LaserScan", name)


if __name__ == "__main__":
    unittest.main()
