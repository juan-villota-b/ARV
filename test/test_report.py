"""Coverage report and map geometry used by the exploration evidence."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))
sys.path.insert(0, str(ROOT / "src" / "arv_core"))

from arv_explore.frontier import FREE, OCCUPIED, UNKNOWN, Grid  # noqa: E402


def _load_report():
    spec = importlib.util.spec_from_file_location(
        "exploration_report", ROOT / "tools" / "exploration_report.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


report_module = _load_report()


def make_grid(width: int = 40, height: int = 30, value: int = FREE, origin=(0.0, 0.0)) -> Grid:
    data = [value] * (width * height)
    grid = Grid(width, height, 0.05, origin[0], origin[1], data)
    for i in range(width):
        grid.set(i, 0, OCCUPIED)
        grid.set(i, height - 1, OCCUPIED)
    for j in range(height):
        grid.set(0, j, OCCUPIED)
        grid.set(width - 1, j, OCCUPIED)
    return grid


class CoverageTests(unittest.TestCase):
    def test_identical_maps_are_fully_covered(self) -> None:
        reference = make_grid()
        explored = reference.copy()
        result = report_module.coverage(explored, reference)
        self.assertEqual(result["known_fraction"], 1.0)
        self.assertEqual(result["offset_cells"], [0, 0])

    def test_unknown_map_has_no_coverage(self) -> None:
        reference = make_grid()
        explored = make_grid(value=UNKNOWN)
        result = report_module.coverage(explored, reference)
        self.assertEqual(result["known_fraction"], 0.0)
        self.assertEqual(result["unknown_fraction"], 1.0)

    def test_origin_offset_is_compensated(self) -> None:
        reference = make_grid()
        # Same map shifted one metre right and up in world coordinates.
        explored = make_grid(origin=(1.0, 1.0))
        result = report_module.coverage(explored, reference)
        self.assertEqual(result["offset_cells"], [-20, -20])
        self.assertLess(result["known_fraction"], 1.0)

    def test_room_coverage_uses_the_plan_start_pose(self) -> None:
        reference = make_grid()
        # A room rectangle in world coordinates one metre right/up of the map
        # origin: with start (1, 1, 0) it maps onto the reference centre.
        result = report_module.coverage(
            reference.copy(),
            reference,
            room_rectangles=[("sala", 2.0, 1.75, 1.0, 0.5)],
            plan_start=(1.0, 1.0, 0.0),
        )
        self.assertGreater(result["rooms"][0]["free_cells"], 0)
        self.assertEqual(result["rooms"][0]["known_fraction"], 1.0)

    def test_trajectory_summary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "trajectory.jsonl"
            path.write_text(
                '{"x": 0, "y": 0}\n{"x": 3, "y": 0}\n{"x": 3, "y": 4}\n',
                encoding="utf-8",
            )
            summary = report_module.trajectory_summary(path)
        self.assertEqual(summary["points"], 3)
        self.assertAlmostEqual(summary["length_m"], 7.0)


class LabelGeometryTests(unittest.TestCase):
    def test_world_image_round_trip(self) -> None:
        from arv_explore.labeler import image_to_world, world_to_image

        grid = make_grid()
        for x, y in ((0.25, 0.25), (1.0, 0.75), (1.9, 1.35)):
            column, row = world_to_image(grid, x, y)
            back = image_to_world(grid, column, row)
            self.assertAlmostEqual(back[0], x)
            self.assertAlmostEqual(back[1], y)

    def test_click_on_a_wall_is_rejected(self) -> None:
        from arv_explore.labeler import INVALID_POINT_MESSAGE, safe_point

        grid = make_grid()
        point, reason = safe_point(grid, 0.0, 0.0)
        self.assertIsNone(point)
        self.assertEqual(reason, INVALID_POINT_MESSAGE)

    def test_safe_click_keeps_the_clearance(self) -> None:
        from arv_explore.labeler import SAFE_CLEARANCE_M, safe_point

        grid = make_grid()
        point, reason = safe_point(grid, 0.75, 0.75)
        self.assertEqual(reason, "")
        self.assertIsNotNone(point)
        cell = grid.world_to_cell(*point)
        self.assertGreaterEqual(grid.clearance_m(*cell), SAFE_CLEARANCE_M)

    def test_site_with_a_wall_waypoint_is_rejected(self) -> None:
        from arv_explore.labeler import validate_room_points
        from arv_explore.naming import LabelSet, NamingError, RoomLabel

        grid = make_grid()
        labels = LabelSet(
            house="test",
            map_yaml="map.yaml",
            rooms=[RoomLabel("sala", 0.0, 0.0)],
        )
        with self.assertRaises(NamingError):
            validate_room_points(grid, labels)

    def test_preview_is_written(self) -> None:
        from arv_explore.labeler import render_preview
        from arv_explore.naming import LabelSet, RoomLabel

        grid = make_grid()
        labels = LabelSet(house="test", map_yaml="map.yaml", rooms=[RoomLabel("sala", 0.75, 0.75)])
        with tempfile.TemporaryDirectory() as temporary:
            output = render_preview(grid, labels, Path(temporary) / "preview.png")
            self.assertTrue(output.exists())
            self.assertGreater(output.stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
