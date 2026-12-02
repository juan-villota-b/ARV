"""Pure tests for the mapping grid: A*, clearance and resampling."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

from arv_explore.grid_planner import GridMap, astar, resample  # noqa: E402

MAP = ROOT / "maps" / "_test_gt.yaml"


class GridPlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = GridMap.load(MAP)

    def test_start_is_free(self):
        self.assertTrue(self.grid.is_free(*self.grid.world_to_cell(0.0, 0.0)))

    def test_roundtrip(self):
        i, j = self.grid.world_to_cell(1.0, 2.0)
        x, y = self.grid.cell_to_world(i, j)
        self.assertAlmostEqual(x, 1.0, delta=self.grid.resolution)
        self.assertAlmostEqual(y, 2.0, delta=self.grid.resolution)

    def test_path_reaches_room(self):
        goal = (5.1, 0.5)  # cocina in the _test plan
        path = astar(self.grid, (0.0, 0.0), goal, clearance_cells=2)
        self.assertGreater(len(path), 5)
        self.assertLess(math.hypot(path[0][0], path[0][1]), 0.6)
        self.assertLess(math.hypot(path[-1][0] - goal[0], path[-1][1] - goal[1]), 0.6)

    def test_resample_spacing(self):
        path = astar(self.grid, (0.0, 0.0), (5.1, 0.5), clearance_cells=2)
        reduced = resample(path, spacing=0.35)
        self.assertLess(len(reduced), len(path))
        # The final goal point is appended even when it is closer than the
        # spacing; every other segment must respect the resampling distance.
        for first, second in list(zip(reduced, reduced[1:]))[:-1]:
            self.assertGreaterEqual(
                math.hypot(second[0] - first[0], second[1] - first[1]), 0.30
            )

    def test_wall_is_not_clear(self):
        for row in range(self.grid.height):
            for col in range(self.grid.width):
                if not self.grid.is_free(col, row):
                    self.assertFalse(self.grid.is_clear(col, row, 1))
                    return
        self.fail("test map has no occupied cell")


if __name__ == "__main__":
    unittest.main()
