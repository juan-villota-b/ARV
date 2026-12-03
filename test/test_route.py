"""Route planning (A*) and waypoint following over a known map.

These tests use the real house-1 map (the same one Nav2 and AMCL load) for the
planner, and a small kinematic fake robot for the follower. No ROS needed.
"""

from __future__ import annotations

import heapq
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

from arv_core.grid_planner import (  # noqa: E402
    GridMap,
    astar_cells,
    plan_route,
    route_clearance_m,
)
from arv_core.path_follow import FollowParams, PathFollower  # noqa: E402
from arv_core.site import Site  # noqa: E402

NB = (
    (-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
    (-1, -1, math.sqrt(2)), (-1, 1, math.sqrt(2)),
    (1, -1, math.sqrt(2)), (1, 1, math.sqrt(2)),
)


def _dijkstra(grid: GridMap, start, goal, margin: int):
    """Reference optimum for the same graph the A* uses."""
    dist: dict[tuple[int, int], float] = {start: 0.0}
    heap: list[tuple[float, tuple[int, int]]] = [(0.0, start)]
    while heap:
        cost, cell = heapq.heappop(heap)
        if cost > dist.get(cell, math.inf) + 1e-12:
            continue
        if cell == goal:
            return cost
        for di, dj, step in NB:
            nxt = (cell[0] + di, cell[1] + dj)
            if not grid.is_clear(nxt[0], nxt[1], margin):
                continue
            if di and dj and (
                not grid.is_clear(cell[0] + di, cell[1], margin)
                or not grid.is_clear(cell[0], cell[1] + dj, margin)
            ):
                continue
            if cost + step < dist.get(nxt, math.inf) - 1e-12:
                dist[nxt] = cost + step
                heapq.heappush(heap, (cost + step, nxt))
    return None

MAP = ROOT / "maps" / "msd-040a1411-piso-compacto.yaml"
SALA = (2.82, -0.77)  # the pose that made NavFn abort with "tolerance 0.3"
HOME = (0.0, 0.0)
BANO = (-3.03, -2.75)


class FakeRobot:
    """Minimal differential-drive robot that integrates velocity commands."""

    def __init__(self, x: float = 0.0, y: float = 0.0, yaw: float = 0.0) -> None:
        self.x, self.y, self.yaw = x, y, yaw
        self.time = 0.0
        self.clearance_m: float | None = None
        self.sectors: dict[float, float] = {}
        self.stopped = False
        self.cut_at: float | None = None
        self.commands: list[tuple[float, float]] = []
        self.log: list[tuple[float, float, float]] = []

    def pose(self):
        return (self.x, self.y, self.yaw)

    def clearance(self):
        return self.clearance_m

    def sector_clearance(self, center_deg: float, half_width_deg: float = 25.0):
        if abs(center_deg) < 1.0:
            return self.clearance_m
        return self.sectors.get(round(center_deg))

    def min_clearance(self):
        values = [self.clearance_m, *self.sectors.values()]
        present = [value for value in values if value is not None]
        return min(present) if present else None

    def publish(self, linear: float, angular: float) -> None:
        self.commands.append((linear, angular))
        self.log.append((self.time, linear, angular))

    def pause(self, seconds: float) -> None:
        linear, angular = self.commands[-1] if self.commands else (0.0, 0.0)
        dt = min(seconds, 0.08)
        self.x += linear * dt * math.cos(self.yaw)
        self.y += linear * dt * math.sin(self.yaw)
        self.yaw += angular * dt
        self.time += dt

    def abort(self):
        if self.stopped:
            return "stopped"
        if self.cut_at is not None and self.time >= self.cut_at:
            return "stopped"
        return None


class RoutePlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = GridMap.load(MAP)

    def test_route_from_the_sealed_room(self):
        """The pose that NavFn could not plan from must have an A* route."""
        plan = plan_route(self.grid, SALA, HOME, clearance_cells=3)
        self.assertIsNotNone(plan)
        self.assertGreater(len(plan.points), 2)
        self.assertLess(plan.length(), 12.0)

    def test_route_crosses_the_house(self):
        plan = plan_route(self.grid, SALA, BANO, clearance_cells=3)
        self.assertIsNotNone(plan)
        for x, y in plan.points:
            self.assertTrue(self.grid.is_free(*self.grid.world_to_cell(x, y)))

    def test_route_is_shorter_than_a_detour(self):
        plan = plan_route(self.grid, HOME, SALA, clearance_cells=3)
        self.assertIsNotNone(plan)
        straight = math.hypot(SALA[0] - HOME[0], SALA[1] - HOME[1])
        self.assertGreaterEqual(plan.length(), straight - 1e-6)
        self.assertLess(plan.length(), 2.0 * straight + 1.0)

    def test_goal_on_a_wall_snaps_to_a_free_cell(self):
        def touches_free(i, j):
            return any(
                self.grid.is_free(i + di, j + dj)
                for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1))
            )

        wall = next(
            (i, j)
            for j in range(10, self.grid.height - 10)
            for i in range(10, self.grid.width - 10)
            if not self.grid.is_free(i, j) and touches_free(i, j)
        )
        x, y = self.grid.cell_to_world(*wall)
        plan = plan_route(self.grid, SALA, (x, y), clearance_cells=0)
        self.assertIsNotNone(plan)
        self.assertTrue(plan.goal_adjusted)
        self.assertTrue(self.grid.is_free(*self.grid.world_to_cell(*plan.goal)))

    def test_no_route_between_sealed_rooms(self):
        width, height = 20, 10
        data = bytearray([254] * (width * height))
        for j in range(height):
            row = height - 1 - j
            data[row * width + 5] = 0
        grid = GridMap(
            width=width,
            height=height,
            resolution=0.1,
            origin_x=0.0,
            origin_y=0.0,
            data=bytes(data),
        )
        self.assertIsNone(plan_route(grid, (0.2, 0.5), (0.8, 0.5), clearance_cells=0))


class RouteClearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid = GridMap.load(MAP)
        cls.site = Site.load(ROOT / "sites" / "site_msd-040a1411-piso-compacto.yaml")

    def test_distance_field_is_cached(self):
        self.assertIs(self.grid.clearance_cells(), self.grid.clearance_cells())

    def test_every_waypoint_pair_has_a_safe_route(self):
        for first in self.site.waypoints.values():
            for second in self.site.waypoints.values():
                if math.hypot(first.x - second.x, first.y - second.y) < 0.01:
                    continue
                plan = plan_route(
                    self.grid,
                    (first.x, first.y),
                    (second.x, second.y),
                    clearance_cells=5,
                    spacing=0.20,
                    soft_clearance_cells=8,
                    soft_cost_weight=2.0,
                    min_clearance_m=0.18,
                )
                self.assertIsNotNone(plan, f"{first.name} -> {second.name}")
                self.assertGreaterEqual(
                    plan.min_clearance_m,
                    0.18,
                    f"{first.name} -> {second.name}",
                )

    def test_polyline_clearance_matches_the_measurement(self):
        plan = plan_route(
            self.grid,
            HOME,
            SALA,
            clearance_cells=5,
            spacing=0.20,
            soft_clearance_cells=8,
            soft_cost_weight=2.0,
        )
        self.assertIsNotNone(plan)
        measured = route_clearance_m(self.grid, plan.points)
        self.assertAlmostEqual(measured, plan.min_clearance_m, places=9)
        self.assertGreater(plan.min_clearance_m, 0.18)


class PathFollowerTests(unittest.TestCase):
    def follow(self, robot: FakeRobot, path):
        follower = PathFollower(robot, FollowParams(), clock=lambda: robot.time)
        return follower.follow(path)

    def test_reaches_a_straight_goal(self):
        robot = FakeRobot()
        status, reason = self.follow(robot, [(0.0, 0.0), (0.4, 0.0)])
        self.assertEqual(status, "ok", reason)
        self.assertLess(math.hypot(robot.x - 0.4, robot.y), 0.13)
        self.assertEqual(robot.commands[-1], (0.0, 0.0))

    def test_turns_before_advancing(self):
        robot = FakeRobot()
        status, reason = self.follow(robot, [(0.0, 0.0), (0.0, 0.4)])
        self.assertEqual(status, "ok", reason)
        self.assertLess(math.hypot(robot.x, robot.y - 0.4), 0.13)

    def test_obstacle_ahead_blocks_without_contact(self):
        robot = FakeRobot()
        robot.clearance_m = 0.20
        robot.sectors[70.0] = 0.10
        robot.sectors[-70.0] = 0.10
        robot.sectors[180.0] = 0.10
        status, reason = self.follow(robot, [(0.0, 0.0), (0.4, 0.0)])
        self.assertEqual(status, "blocked")
        self.assertIn("obstacle", reason)
        self.assertLessEqual(max(linear for _, linear, _ in robot.log), 0.0)
        self.assertEqual(robot.commands[-1], (0.0, 0.0))

    def test_obstacle_ahead_backs_up_when_rear_is_clear(self):
        robot = FakeRobot()
        robot.clearance_m = 0.20
        robot.sectors[180.0] = 0.60
        status, reason = self.follow(robot, [(0.0, 0.0), (0.4, 0.0)])
        self.assertEqual(status, "blocked")
        self.assertTrue(any(linear < 0.0 for _, linear, _ in robot.log))
        self.assertEqual(robot.commands[-1], (0.0, 0.0))

    def test_pure_pursuit_keeps_forward_motion_through_waypoints(self):
        robot = FakeRobot()
        status, reason = self.follow(
            robot, [(0.0, 0.0), (0.3, 0.0), (0.6, 0.0), (0.9, 0.0)]
        )
        self.assertEqual(status, "ok", reason)
        moving = [linear for _, linear, _ in robot.log if linear > 0.0]
        self.assertGreater(len(moving), 5)
        self.assertLess(math.hypot(robot.x - 0.9, robot.y), 0.12)

    def test_speed_slows_down_near_an_obstacle(self):
        robot = FakeRobot()
        robot.clearance_m = 0.35
        follower = PathFollower(
            robot,
            FollowParams(safety_stop_m=0.24, safety_slow_m=0.55),
            clock=lambda: robot.time,
        )
        status, reason = follower.follow([(0.0, 0.0), (0.4, 0.0)])
        self.assertEqual(status, "ok", reason)
        moving = [linear for _, linear, _ in robot.log if linear > 0]
        self.assertTrue(moving)
        self.assertLess(max(moving), FollowParams().linear_speed)

    def test_tight_goal_does_not_collide(self):
        robot = FakeRobot()
        robot.clearance_m = 0.30
        status, reason = self.follow(robot, [(0.0, 0.0), (0.4, 0.0)])
        self.assertEqual(status, "ok", reason)
        self.assertGreaterEqual(robot.clearance_m, 0.24)

    def test_stop_wins_over_the_route(self):
        robot = FakeRobot()
        robot.stopped = True
        status, reason = self.follow(robot, [(0.0, 0.0), (0.4, 0.0)])
        self.assertEqual(status, "stopped")
        self.assertEqual(robot.commands[-1], (0.0, 0.0))

    def test_empty_path_fails(self):
        robot = FakeRobot()
        status, reason = self.follow(robot, [])
        self.assertEqual(status, "failed")
        self.assertIn("empty", reason)

    def test_goal_yaw_is_reached(self):
        robot = FakeRobot()
        follower = PathFollower(robot, FollowParams(), clock=lambda: robot.time)
        status, reason = follower.follow(
            [(0.0, 0.0), (0.5, 0.0)], goal_yaw=math.pi / 2.0
        )
        self.assertEqual(status, "ok", reason)
        error = math.atan2(math.sin(robot.yaw - math.pi / 2.0), math.cos(robot.yaw - math.pi / 2.0))
        self.assertLess(abs(error), 0.2)

    def test_only_zero_commands_after_stop(self):
        robot = FakeRobot()
        robot.cut_at = 0.3
        self.follow(robot, [(0.0, 0.0), (0.35, 0.0), (0.7, 0.0), (1.05, 0.0)])
        after = [entry for entry in robot.log if entry[0] >= 0.3]
        self.assertTrue(after)
        self.assertTrue(all(linear == 0.0 and angular == 0.0 for _, linear, angular in after))

    def test_route_deadline_stops(self):
        robot = FakeRobot()
        follower = PathFollower(robot, FollowParams(), clock=lambda: robot.time)
        status, reason = follower.follow([(0.0, 0.0), (1.0, 0.0)], deadline=0.2)
        self.assertEqual(status, "failed")
        self.assertIn("deadline", reason)
        self.assertEqual(robot.commands[-1], (0.0, 0.0))

    def test_already_at_target_does_not_spin(self):
        robot = FakeRobot(x=0.0, y=0.0, yaw=0.0)
        self.follow(robot, [(0.0, 0.0), (0.0, 0.0)])
        self.assertTrue(all(linear == 0.0 for linear, _ in robot.commands))


class RouteOptimalityTests(unittest.TestCase):
    def test_astar_matches_dijkstra(self):
        for seed in range(20):
            rnd = random.Random(seed)
            width, height = 24, 18
            data = bytearray([254] * (width * height))
            for _ in range(70):
                data[(height - 1 - rnd.randrange(1, height - 1)) * width + rnd.randrange(1, width - 1)] = 0
            grid = GridMap(width, height, 0.05, 0.0, 0.0, bytes(data))
            margin = seed % 3
            free = [
                (i, j)
                for j in range(height)
                for i in range(width)
                if grid.is_clear(i, j, margin)
            ]
            if len(free) < 5:
                continue
            start, goal = rnd.choice(free), rnd.choice(free)
            path = astar_cells(grid, start, goal, margin)
            optimum = _dijkstra(grid, start, goal, margin)
            if optimum is None:
                self.assertEqual(path, [])
                continue
            self.assertTrue(path)
            length = sum(
                math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(path, path[1:])
            )
            self.assertAlmostEqual(length, optimum, places=9)

    def test_no_corner_cutting(self):
        data = bytearray([254] * 9)
        data[7] = 0  # cell (1, 0): east of the start
        data[3] = 0  # cell (0, 1): north of the start
        grid = GridMap(3, 3, 1.0, 0.0, 0.0, bytes(data))
        self.assertEqual(astar_cells(grid, (0, 0), (1, 1), 0), [])

    def test_unknown_blocks_the_route(self):
        width, height = 40, 30
        data = bytearray([254] * (width * height))
        for j in range(height):
            data[(height - 1 - j) * width + 20] = 205
        grid = GridMap(width, height, 0.05, 0.0, 0.0, bytes(data))
        self.assertIsNone(plan_route(grid, (0.2, 0.7), (1.6, 0.7), clearance_cells=0))

    def test_goal_on_unknown_snaps_within_radius(self):
        width, height = 40, 30
        data = bytearray([254] * (width * height))
        data[(height - 1 - 15) * width + 20] = 205
        grid = GridMap(width, height, 0.05, 0.0, 0.0, bytes(data))
        x, y = grid.cell_to_world(20, 15)
        plan = plan_route(grid, (0.2, 0.2), (x, y), clearance_cells=0)
        self.assertIsNotNone(plan)
        self.assertTrue(plan.goal_adjusted)
        self.assertLessEqual(
            math.hypot(plan.goal[0] - x, plan.goal[1] - y), 12 * 0.05 * math.sqrt(2)
        )


if __name__ == "__main__":
    unittest.main()
