"""Pure-core unit tests: contract, site, affordances, planner, language, motion."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "tools"))

from arv_core import contract, language, motion  # noqa: E402
from arv_core.affordances import Affordances  # noqa: E402
from arv_core.planner import plan  # noqa: E402
from arv_core.site import Site, SiteError, normalize_name  # noqa: E402
from plan2world import room_display_name  # noqa: E402
from research_to_plans import display_name  # noqa: E402

SITE_PATH = ROOT / "sites" / "site__test.yaml"


def command(skill: str, **fields):
    base = {
        "skill": skill,
        "place": None,
        "places": [],
        "distance_m": None,
        "angle_deg": None,
        "direction": None,
        "standoff_m": None,
        "magnitude": None,
        "condition": "none",
        "target": None,
        "heading": None,
        "repetitions": None,
        "mods": [],
        "conf": 1.0,
    }
    base.update(fields)
    return base


def doc(*commands, relation=None, status="accepted"):
    return {
        "contract_version": "1.1.0",
        "status": status,
        "noul": 1.0,
        "n_cmds": len(commands),
        "relation": relation,
        "commands": list(commands),
    }


CTX = {
    "odometry": True,
    "lidar": True,
    "map_loaded": True,
    "localized": True,
    "clearance_m": 1.0,
    "rear_clearance_m": 1.0,
}


class ContractTests(unittest.TestCase):
    def test_valid_goto(self):
        self.assertEqual(contract.validate(doc(command("GOTO", place="sala"))), [])

    def test_unknown_skill(self):
        errors = contract.validate(doc(command("FLY", place="sala")))
        self.assertTrue(any("not in catalog" in error for error in errors))

    def test_more_than_five_commands(self):
        errors = contract.validate(doc(*[command("STATUS") for _ in range(6)]))
        self.assertTrue(any("exceed" in error for error in errors))

    def test_range(self):
        errors = contract.validate(doc(command("MOVE_DISTANCE", distance_m=9.0)))
        self.assertTrue(any("outside" in error for error in errors))

    def test_rejected_with_commands(self):
        errors = contract.validate(doc(command("GOTO", place="sala"), status="rejected"))
        self.assertTrue(any("must not carry" in error for error in errors))

    def test_review_without_commands_is_a_valid_abstention(self):
        self.assertEqual(contract.validate(doc(status="review")), [])

    def test_accepted_without_commands_is_invalid(self):
        errors = contract.validate(doc(status="accepted"))
        self.assertTrue(any("requires at least one command" in error for error in errors))

    def test_patrol_requires_places(self):
        errors = contract.validate(doc(command("PATROL", places=[])))
        self.assertTrue(any("PATROL requires" in error for error in errors))


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = Site.load(SITE_PATH)

    def test_normalize(self):
        self.assertEqual(normalize_name("  Baño   Nº2 "), "bano no2")
        casa = Site.load(ROOT / "sites" / "site_msd-040a1411-piso-compacto.yaml")
        self.assertEqual(casa.resolve("habitación dos").name, "dormitorio_2")

    def test_resolve_name_and_alias(self):
        self.assertEqual(self.site.resolve("sala").name, "sala")
        self.assertEqual(self.site.resolve("living").name, "sala")
        self.assertEqual(self.site.resolve("LA SALA").name, "sala")

    def test_unknown_place(self):
        self.assertIsNone(self.site.resolve("garage"))

    def test_home(self):
        home = self.site.home()
        self.assertIsNotNone(home)
        self.assertEqual((home.x, home.y, home.yaw), (0.0, 0.0, 0.0))

    def test_unknown_numbered_place_is_not_guessed(self):
        casa = Site.load(ROOT / "sites" / "site_msd-040a1411-piso-compacto.yaml")
        self.assertEqual(casa.missing_numbered_instance("ve al baño 2"), "bano 2")
        self.assertIsNone(casa.missing_numbered_instance("ve al baño 1"))
        self.assertIsNone(casa.missing_numbered_instance("ve a la habitación 2"))
        self.assertIsNone(casa.missing_numbered_instance("ve a la habitación dos"))
        self.assertEqual(
            casa.missing_numbered_instance("ve a la habitación tres"),
            "habitacion 3",
        )
        self.assertIsNone(self.site.missing_numbered_instance("girá 90 grados"))
        self.assertIsNone(self.site.missing_numbered_instance("avanzá 2 metros"))

    def test_duplicate_alias_rejected(self, tmp_path=None):
        import tempfile

        data = {
            "name": "dup",
            "waypoints": {
                "a": {"pose": [0, 0, 0], "aliases": ["comun"]},
                "b": {"pose": [1, 0, 0], "aliases": ["comun"]},
            },
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as handle:
            import yaml

            yaml.safe_dump(data, handle)
            path = handle.name
        with self.assertRaises(SiteError):
            Site.load(path)
        Path(path).unlink()


class AffordanceTests(unittest.TestCase):
    def test_range(self):
        aff = Affordances.load()
        reasons = aff.check("MOVE_DISTANCE", {"distance_m": 9.0}, CTX)
        self.assertTrue(any("outside" in reason for reason in reasons))

    def test_localization_required(self):
        aff = Affordances.load()
        reasons = aff.check("GOTO", {}, {**CTX, "localized": False})
        self.assertTrue(any("localized" in reason for reason in reasons))

    def test_move_until_place_requires_localization(self):
        aff = Affordances.load()
        reasons = aff.check(
            "MOVE_UNTIL", {"mode": "place"}, {**CTX, "localized": False}
        )
        self.assertTrue(any("localized" in reason for reason in reasons))

    def test_clearance_guard(self):
        aff = Affordances.load()
        reasons = aff.check("MOVE_DISTANCE", {"distance_m": 1.0}, {**CTX, "clearance_m": 0.1})
        self.assertTrue(any("clearance" in reason for reason in reasons))


class PlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = Site.load(SITE_PATH)
        cls.aff = Affordances.load()

    def test_goto_resolves_pose(self):
        result = plan(doc(command("GOTO", place="cocina")), self.site, self.aff, CTX)
        self.assertTrue(result.accepted, result.errors)
        target = result.steps[0].params["target"]
        self.assertEqual(target["name"], "cocina")
        self.assertAlmostEqual(target["x"], 5.1)

    def test_unknown_place_lists_known(self):
        result = plan(doc(command("GOTO", place="garage")), self.site, self.aff, CTX)
        self.assertFalse(result.accepted)
        self.assertIn("known places", result.errors[0])
        self.assertIn("sala", result.errors[0])

    def test_sequence_order(self):
        contract_doc = doc(
            command("GOTO", place="sala"),
            command("RETURN_HOME"),
            relation="sequence",
        )
        result = plan(contract_doc, self.site, self.aff, CTX)
        self.assertTrue(result.accepted, result.errors)
        self.assertEqual([step.skill for step in result.steps], ["GOTO", "RETURN_HOME"])

    def test_approach_offset(self):
        site = Site.load(SITE_PATH)
        waypoint = site.resolve("cocina")
        waypoint = type(waypoint)(
            **{**waypoint.__dict__, "yaw": 0.0}
        )
        site.waypoints["cocina"] = waypoint
        result = plan(
            doc(command("APPROACH", place="cocina", standoff_m=0.5)), site, self.aff, CTX
        )
        self.assertTrue(result.accepted, result.errors)
        target = result.steps[0].params["target"]
        self.assertAlmostEqual(target["x"], waypoint.x - 0.5)

    def test_move_distance_invert(self):
        result = plan(
            doc(command("MOVE_DISTANCE", distance_m=1.0, direction="forward", mods=["invert"])),
            self.site,
            self.aff,
            CTX,
        )
        self.assertTrue(result.accepted, result.errors)
        self.assertEqual(result.steps[0].params["direction"], "backward")

    def test_rotate_invert(self):
        result = plan(
            doc(command("ROTATE", angle_deg=90, mods=["invert"])), self.site, self.aff, CTX
        )
        self.assertTrue(result.accepted, result.errors)
        self.assertEqual(result.steps[0].params["angle_deg"], -90)

    def test_patrol_expands_places(self):
        result = plan(
            doc(command("PATROL", places=["sala", "cocina"], repetitions=2)),
            self.site,
            self.aff,
            CTX,
        )
        self.assertTrue(result.accepted, result.errors)
        self.assertEqual(len(result.steps[0].params["targets"]), 2)
        self.assertEqual(result.steps[0].params["repetitions"], 2)

    def test_stop_always_plans(self):
        result = plan(doc(command("STOP")), self.site, self.aff, {})
        self.assertTrue(result.accepted)
        self.assertEqual(result.steps[0].skill, "STOP")

    def test_move_until_place_resolves_target_pose(self):
        result = plan(
            doc(command("MOVE_UNTIL", target="place", place="cocina")),
            self.site,
            self.aff,
            CTX,
        )
        self.assertTrue(result.accepted, result.errors)
        target = result.steps[0].params["target_pose"]
        self.assertEqual(target["name"], "cocina")
        self.assertAlmostEqual(target["x"], 5.1)

    def test_rejected_status_is_not_executable(self):
        result = plan(
            doc(command("GOTO", place="sala"), status="rejected"), self.site, self.aff, CTX
        )
        self.assertFalse(result.accepted)

    def test_review_without_commands_is_a_clarification(self):
        result = plan(doc(status="review"), self.site, self.aff, CTX)
        self.assertFalse(result.accepted)
        self.assertEqual(result.status, "review")


class LanguageTests(unittest.TestCase):
    def test_stop_phrases(self):
        for text in ("pará", "para", "detente", "detente por favor", "STOP", "alto", "frena"):
            self.assertTrue(language.is_stop_command(text), text)

    def test_not_stop(self):
        for text in ("ve para la sala", "para la cocina", "avanzá un metro", "girá"):
            self.assertFalse(language.is_stop_command(text), text)

    def test_parameter_is_not_stop(self):
        self.assertFalse(language.is_stop_command("parámetros"))


class FastPathLanguageTests(unittest.TestCase):
    def test_parse_spin(self):
        self.assertEqual(language.parse_spin("date cinco vueltas"), 5)
        self.assertEqual(language.parse_spin("da 3 vueltas"), 3)
        self.assertIsNone(language.parse_spin("girá noventa grados"))

    def test_parse_repetitions(self):
        self.assertEqual(language.parse_repetitions("patrullá dos veces"), 2)
        self.assertEqual(language.parse_repetitions("3 veces"), 3)
        self.assertIsNone(language.parse_repetitions("una vuelta"))

    def test_move_until_phrase(self):
        self.assertTrue(language.wants_move_until("avanzá hasta que veas algo"))
        self.assertFalse(language.wants_move_until("avanzá un metro"))

    def test_spin_plans(self):
        site = Site.load(SITE_PATH)
        aff = Affordances.load()
        result = plan(
            doc(command("SPIN", turns=5.0)), site, aff, CTX
        )
        self.assertTrue(result.accepted, result.errors)
        self.assertEqual(result.steps[0].params["turns"], 5.0)


class RoomLabelTests(unittest.TestCase):
    def test_display_names_are_human(self):
        self.assertEqual(display_name("dormitorio_2", 1), "habitación 2")
        self.assertEqual(display_name("bano_1", 1), "baño")
        self.assertEqual(display_name("bano_2", 2), "baño 2")
        self.assertEqual(display_name("sala_comedor", 1), "sala")
        self.assertEqual(display_name("pasillo_1", 1), "corredor")
        self.assertEqual(display_name("cocina", 1), "cocina")

    def test_old_plan_display_name_is_normalised(self):
        room = {"name": "dormitorio_1", "display_name": "dormitorio 1"}
        self.assertEqual(room_display_name(room, 1), "habitación 1")
        room = {"name": "pasillo_1", "display_name": "pasillo 1"}
        self.assertEqual(room_display_name(room, 1), "corredor")


class MotionTests(unittest.TestCase):
    def test_wrap(self):
        self.assertAlmostEqual(motion.wrap_angle(3 * math.pi), math.pi)
        self.assertAlmostEqual(abs(motion.wrap_angle(-3 * math.pi)), math.pi)

    def test_approach_goal(self):
        x, y, yaw = motion.approach_goal(2.0, 0.0, 0.0, 0.5)
        self.assertEqual((x, y, yaw), (1.5, 0.0, 0.0))

    def test_heading(self):
        self.assertAlmostEqual(motion.heading_to(0, 0, 0, 1), math.pi / 2)

    def test_speed_factor(self):
        self.assertLess(motion.speed_factor(["slow"]), motion.speed_factor([]))
        self.assertLess(motion.speed_factor(["careful"]), motion.speed_factor(["slow"]))

    def test_front_min_range(self):
        ranges = [1.0, 2.0, 0.5, 3.0, 4.0]
        angle_min = -math.pi
        increment = math.pi / 2
        # index 3 is angle +pi/2 (left), index 2 is 0 (front)
        self.assertAlmostEqual(
            motion.front_min_range(ranges, angle_min, increment, 20.0), 0.5
        )







class UnsupportedActionTests(unittest.TestCase):
    def test_rejects_manipulation(self):
        for text in ("abrí la puerta", "cerrá la ventana", "agarrá la taza", "subí las escaleras"):
            self.assertIsNotNone(language.unsupported_action(text), text)

    def test_allows_navigation(self):
        for text in ("ve a la cocina", "avanzá un metro", "girá noventa grados", "volvé"):
            self.assertIsNone(language.unsupported_action(text), text)


if __name__ == "__main__":
    unittest.main()
