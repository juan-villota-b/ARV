"""Frontier exploration law, planning and room segmentation without ROS."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

from arv_explore.frontier import (  # noqa: E402
    FREE,
    OCCUPIED,
    UNKNOWN,
    ExplorerParams,
    Frontier,
    FrontierExplorer,
    Grid,
    find_frontiers,
    frontier_cells,
    plan_path,
    segment_rooms,
)

RESOLUTION = 0.05


def make_house(
    *,
    width: int = 120,
    height: int = 100,
    doors: tuple[tuple[int, int, int], ...] = ((40, 42, 58), (80, 42, 58)),
) -> Grid:
    """Synthetic three-room house: outer walls and two walls with one door."""
    data = [FREE] * (width * height)
    grid = Grid(width, height, RESOLUTION, 0.0, 0.0, data)
    for i in range(width):
        for j in (0, 1, height - 2, height - 1):
            grid.set(i, j, OCCUPIED)
    for j in range(height):
        for i in (0, 1, width - 2, width - 1):
            grid.set(i, j, OCCUPIED)
    for column, door_start, door_end in doors:
        for j in range(height):
            if door_start <= j <= door_end:
                continue
            for di in (0, 1):
                grid.set(column + di, j, OCCUPIED)
    return grid


def reveal(known: Grid, truth: Grid, x: float, y: float, radius: float = 2.4) -> None:
    """Simulate a 360-degree lidar: copy visible truth cells into the map."""
    ci, cj = known.world_to_cell(x, y)
    r_cells = int(radius / truth.resolution)
    for dj in range(-r_cells, r_cells + 1):
        for di in range(-r_cells, r_cells + 1):
            if di * di + dj * dj > r_cells * r_cells:
                continue
            i, j = ci + di, cj + dj
            if not truth.in_bounds(i, j):
                continue
            if not _line_of_sight(truth, ci, cj, i, j):
                continue
            known.set(i, j, truth.get(i, j))


def _line_of_sight(grid: Grid, i0: int, j0: int, i1: int, j1: int) -> bool:
    steps = max(abs(i1 - i0), abs(j1 - j0))
    if steps == 0:
        return True
    for step in range(1, steps + 1):
        i = round(i0 + (i1 - i0) * step / steps)
        j = round(j0 + (j1 - j0) * step / steps)
        if grid.get(i, j) == OCCUPIED and (i, j) != (i1, j1):
            return False
    return True


class GridTests(unittest.TestCase):
    def test_yaml_keeps_ros_convention_and_flips_rows(self) -> None:
        path = ROOT / "maps" / "msd-040a1411-piso-compacto_gt.yaml"
        grid = Grid.from_yaml(path)
        self.assertEqual((grid.width, grid.height), (216, 224))
        self.assertGreater(grid.known_free_cells(), 1000)
        # The old map_saver convention: 254 free, 205 unknown, 0 occupied.
        self.assertTrue(any(value == OCCUPIED for value in grid.data))
        self.assertTrue(any(value == UNKNOWN for value in grid.data))
        x, y = grid.cell_to_world(0, 0)
        self.assertAlmostEqual(x, grid.origin_x + RESOLUTION / 2)

    def test_frontier_cells_and_clusters(self) -> None:
        grid = make_house()
        known = Grid(grid.width, grid.height, grid.resolution, 0.0, 0.0, [UNKNOWN] * (grid.width * grid.height))
        reveal(known, grid, 1.0, 2.5)
        cells = frontier_cells(known)
        self.assertTrue(cells)
        frontiers = find_frontiers(known, min_size=2, margin=2)
        self.assertTrue(frontiers)
        self.assertTrue(all(known.is_free(*frontier.cell) for frontier in frontiers))
        self.assertTrue(all(known.is_clear(*frontier.cell, 2) for frontier in frontiers))

    def test_plan_path_goes_through_the_door_with_clearance(self) -> None:
        grid = make_house()
        known = grid.copy()
        path = plan_path(known, (1.0, 2.5), grid.world_to_cell(5.0, 2.5), margin=3)
        self.assertIsNotNone(path)
        self.assertGreater(len(path), 2)
        for x, y in path:
            i, j = grid.world_to_cell(x, y)
            self.assertTrue(known.is_clear(i, j, 3), f"point ({x:.2f}, {y:.2f}) is too close to a wall")

    def test_plan_path_fails_when_door_is_closed(self) -> None:
        grid = make_house()
        for j in range(42, 59):
            grid.set(40, j, OCCUPIED)
            grid.set(41, j, OCCUPIED)
        self.assertIsNone(plan_path(grid, (1.0, 2.5), grid.world_to_cell(5.0, 2.5), margin=3))


class RoomSegmentationTests(unittest.TestCase):
    def test_three_rooms_are_separated_by_doors(self) -> None:
        grid = make_house()
        rooms = segment_rooms(grid)
        self.assertGreaterEqual(len(rooms), 3)
        centers = sorted(room.centroid[0] for room in rooms[:3])
        for center, expected in zip(centers, (1.0, 3.0, 5.0)):
            self.assertAlmostEqual(center, expected, delta=0.25)
        self.assertTrue(all(room.area_m2 > 5.0 for room in rooms))

    def test_no_free_space_returns_no_rooms(self) -> None:
        grid = make_house()
        for j in range(grid.height):
            for i in range(grid.width):
                grid.set(i, j, OCCUPIED)
        self.assertEqual(segment_rooms(grid), [])


class ExplorationLawTests(unittest.TestCase):
    def test_fully_known_house_is_done(self) -> None:
        grid = make_house()
        explorer = FrontierExplorer(ExplorerParams(min_frontier_cells=4))
        decision = explorer.update(grid, (1.0, 2.5, 0.0), now=0.0)
        self.assertEqual(decision.kind, "done")
        self.assertGreater(decision.stats["known_free_m2"], 25.0)

    def test_empty_map_waits(self) -> None:
        grid = make_house()
        unknown = Grid(grid.width, grid.height, grid.resolution, 0.0, 0.0, [UNKNOWN] * (grid.width * grid.height))
        explorer = FrontierExplorer()
        # A pose without any map yet is also a wait, never a movement.
        self.assertEqual(explorer.update(None, (1.0, 2.5, 0.0), 0.0).kind, "wait")
        self.assertEqual(explorer.update(unknown, (1.0, 2.5, 0.0), 0.0).kind, "wait")

    def test_expired_blacklist_does_not_block_done(self) -> None:
        truth = make_house()
        explorer = FrontierExplorer(ExplorerParams(min_frontier_cells=4))
        known = Grid(
            truth.width, truth.height, truth.resolution,
            truth.origin_x, truth.origin_y,
            [UNKNOWN] * (truth.width * truth.height),
        )
        reveal(known, truth, 1.0, 2.5)
        decision = explorer.update(known, (1.0, 2.5, 0.0), now=0.0)
        self.assertEqual(decision.kind, "explore")
        explorer.notify_failure(0.0, "test")
        # A fully known map has no frontier; the expired failure must not turn
        # the final decision into a permanent wait.
        known = truth.copy()
        decision = explorer.update(known, (1.0, 2.5, 0.0), now=31.0)
        self.assertEqual(decision.kind, "done")

    def test_open_room_rim_centroid_does_not_end_exploration(self) -> None:
        """A room-wide frontier rim must be driven to its boundary, not its centroid.

        Regression for the "pizza" map: the whole rim of an open room is one
        cluster whose centroid is the robot itself. Using that centroid as the
        goal made the robot "reach" the frontier without moving and declare the
        house complete after the first sweep.
        """
        width, height = 240, 180
        truth = Grid(width, height, RESOLUTION, 0.0, 0.0, [FREE] * (width * height))
        for i in range(width):
            for j in (0, 1, height - 2, height - 1):
                truth.set(i, j, OCCUPIED)
        for j in range(height):
            for i in (0, 1, width - 2, width - 1):
                truth.set(i, j, OCCUPIED)
        known = Grid(
            width, height, RESOLUTION, 0.0, 0.0, [UNKNOWN] * (width * height)
        )
        pose = (6.0, 4.5, 0.0)
        reveal(known, truth, pose[0], pose[1], radius=3.5)
        explorer = FrontierExplorer(
            ExplorerParams(
                min_frontier_cells=4,
                clearance_cells=5,
                fallback_clearance_cells=2,
            )
        )
        decision = explorer.update(known, pose, now=0.0)
        self.assertEqual(decision.kind, "explore")
        self.assertIsNotNone(decision.goal)
        goal_distance = math.hypot(
            decision.goal[0] - pose[0], decision.goal[1] - pose[1]
        )
        # The rim is ~3.5 m away; the centroid trap gave ~0 m.
        self.assertGreater(goal_distance, 2.5)
        # And after that goal is marked visited the room is not finished yet.
        explorer.notify_spin_done(now=1.0)
        decision = explorer.update(known, decision.goal + (0.0,), now=2.0)
        self.assertIn(decision.kind, {"explore", "wait"})

    def test_law_explores_every_room_and_stops(self) -> None:
        truth = make_house()
        known = Grid(
            truth.width,
            truth.height,
            truth.resolution,
            truth.origin_x,
            truth.origin_y,
            [UNKNOWN] * (truth.width * truth.height),
        )
        pose = (1.0, 2.5, 0.0)
        reveal(known, truth, pose[0], pose[1])
        explorer = FrontierExplorer(
            ExplorerParams(min_frontier_cells=3, clearance_cells=5, fallback_clearance_cells=0)
        )
        now = 0.0
        spins = 0
        steps = 0
        reached_rooms: set[int] = set()
        while steps < 400:
            steps += 1
            decision = explorer.update(known, pose, now)
            if decision.kind == "done":
                break
            if decision.kind == "wait":
                now += 1.0
                continue
            if decision.kind == "spin":
                spins += 1
                reveal(known, truth, pose[0], pose[1])
                explorer.notify_spin_done(now)
                now += 1.0
                continue
            self.assertEqual(decision.kind, "explore")
            path = decision.path
            self.assertTrue(path)
            # Follow the route one point at a time, checking the safety margin.
            for target in path[1:]:
                distance = math.hypot(target[0] - pose[0], target[1] - pose[1])
                substeps = max(1, int(distance / 0.05))
                for index in range(1, substeps + 1):
                    ratio = index / substeps
                    x = pose[0] + (target[0] - pose[0]) * ratio
                    y = pose[1] + (target[1] - pose[1]) * ratio
                    self.assertEqual(
                        truth.get(*truth.world_to_cell(x, y)),
                        FREE,
                        f"route crosses a wall at ({x:.2f}, {y:.2f})",
                    )
                    reveal(known, truth, x, y)
                pose = (target[0], target[1], 0.0)
                room = int(pose[0] // 2.0)
                reached_rooms.add(room)
            now += 5.0
        self.assertEqual(explorer.update(known, pose, now).kind, "done")
        # Every room's known free cells must match the ground truth.
        for j in range(truth.height):
            for i in range(truth.width):
                if truth.is_free(i, j):
                    self.assertNotEqual(
                        known.get(i, j),
                        UNKNOWN,
                        f"cell {truth.cell_to_world(i, j)} never observed",
                    )
        self.assertGreaterEqual(len(reached_rooms), 3)


class DoorGoalTests(unittest.TestCase):
    def test_frontier_goal_is_the_centre_of_the_door(self) -> None:
        """The route must aim at the door opening centre, not at a corner.

        Regression for the exploration that stopped against the door frame:
        the nearest frontier cell was a corner and the robot never entered the
        room, because the red line was not drawn through the middle.
        """
        width, height = 60, 40
        data = [FREE] * (width * height)
        for j in range(height):
            data[j * width + 30] = OCCUPIED
        for j in range(15, 26):
            data[j * width + 30] = UNKNOWN
        for j in range(height):
            for i in range(31, width):
                data[j * width + i] = UNKNOWN
        for i in range(width):
            data[0 * width + i] = OCCUPIED
            data[(height - 1) * width + i] = OCCUPIED
        for j in range(height):
            data[j * width + 0] = OCCUPIED
        grid = Grid(width, height, RESOLUTION, 0.0, 0.0, data)
        pose = (*grid.cell_to_world(10, 20), 0.0)
        explorer = FrontierExplorer(
            ExplorerParams(
                min_frontier_cells=3,
                clearance_cells=5,
                fallback_clearance_cells=2,
            )
        )
        candidates = explorer._candidates(grid, pose, now=0.0)
        self.assertTrue(candidates)
        goal = candidates[0].goal
        centre_x, centre_y = grid.cell_to_world(29, 20)
        self.assertLess(abs(goal[1] - centre_y), 0.12)
        self.assertGreater(goal[0], 1.2)


class FrontierBiasTests(unittest.TestCase):
    def test_front_right_wins_a_tie(self):
        grid = Grid(12, 12, 1.0, 0.0, 0.0, [FREE] * 144)
        left = Frontier(cells=((5, 8),), cell=(5, 8), gain=10.0)
        right = Frontier(cells=((5, 3),), cell=(5, 3), gain=10.0)

        def fake_path(g, start, goal, *, margin=3, **_kwargs):
            gx, gy = g.cell_to_world(*goal)
            return [(start[0], start[1]), (gx, gy)]

        with patch("arv_explore.frontier.find_frontiers", return_value=[left, right]), patch(
            "arv_explore.frontier.plan_path", side_effect=fake_path
        ):
            explorer = FrontierExplorer(
                ExplorerParams(clearance_cells=0, min_frontier_cells=1)
            )
            targets = explorer._candidates(grid, (2.0, 5.0, 0.0), 0.0)
        self.assertEqual(len(targets), 2)
        self.assertEqual(targets[0].frontier.cell, right.cell)


if __name__ == "__main__":
    unittest.main()
