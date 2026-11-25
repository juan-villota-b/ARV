"""Regresiones de robustez: los 207 fallos ciegos, en forma de contrato.

Cada prueba representa un patrón que el test ciego de 5 agentes encontró.
La expectativa es la del manual (`reports/blind-manual.md`), no la del modelo.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402


def _logits(skill: str = "GOTO", n_cmds: int = 1, intent: str = "COMMAND") -> dict:
    out = {}
    for name, size in (
        ("skill", len(data_module.SKILLS)),
        ("place", len(data_module.place_names()) + 1),
        ("place2", len(data_module.place_names()) + 2),
        ("place3", len(data_module.place_names()) + 2),
        ("condition", len(data_module.CONDITIONS)),
        ("magnitude", len(data_module.MAGNITUDES)),
        ("distance", len(data_module.DISTANCES)),
        ("angle", len(data_module.ANGLES)),
        ("direction", 2),
        ("standoff", len(data_module.STANDOFFS)),
        ("target", len(data_module.TARGETS)),
        ("heading", len(data_module.HEADINGS)),
        ("repetitions", len(data_module.REPETITIONS)),
    ):
        out[name] = torch.zeros((3, size))
    out["mods"] = torch.full((3, len(data_module.MODS)), -4.0)
    out["n_cmds"] = torch.full((4,), -4.0)
    out["n_cmds"][n_cmds] = 4.0
    out["relation"] = torch.zeros(len(data_module.RELATIONS))
    out["intent"] = torch.full((len(data_module.INTENTS),), -4.0)
    out["intent"][data_module.INTENTS.index(intent)] = 4.0
    _set_skill(out, 0, skill)
    for name in ("condition", "magnitude", "distance", "angle", "standoff", "repetitions"):
        out[name][0][0] = 6.0
    return out


def _set_skill(out: dict, row: int, skill: str) -> None:
    out["skill"][row] = torch.zeros(len(data_module.SKILLS))
    out["skill"][row][data_module.SKILLS.index(skill)] = 6.0


def _set_place(out: dict, row: int, place: str | None) -> None:
    size = len(data_module.place_names()) + 1
    out["place"][row] = torch.full((size,), -4.0)
    if place is None:
        out["place"][row][size - 1] = 6.0
    else:
        out["place"][row][data_module.place_names().index(place)] = 6.0


class DecodeRobustnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        data_module.set_places(self.spec)

    def test_filler_does_not_add_resume(self) -> None:
        out = _logits("GOTO", n_cmds=2)
        _set_place(out, 0, "cocina")
        result = decode_module.decode_sample(out, "che, andá a la cocina", self.spec)
        self.assertEqual(result["n_cmds"], 1)
        self.assertEqual([c["skill"] for c in result["commands"]], ["GOTO"])
        self.assertEqual(result["commands"][0]["place"], "cocina")

    def test_primero_does_not_add_pause(self) -> None:
        out = _logits("GOTO", n_cmds=3)
        _set_skill(out, 0, "GOTO")
        _set_skill(out, 1, "ROTATE")
        _set_place(out, 0, "cocina")
        result = decode_module.decode_sample(
            out,
            "primero ve a la cocina, luego gira 90 grados a la izquierda",
            self.spec,
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual([c["skill"] for c in result["commands"]], ["GOTO", "ROTATE"])
        self.assertNotIn("PAUSE", [c["skill"] for c in result["commands"]])

    def test_condition_clause_is_not_a_command(self) -> None:
        out = _logits("PATROL", n_cmds=3)
        _set_skill(out, 0, "PATROL")
        _set_skill(out, 1, "STOP")
        _set_skill(out, 2, "PAUSE")
        result = decode_module.decode_sample(
            out, "si hay alguien en la sala, detente y pausa", self.spec
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual([c["skill"] for c in result["commands"]], ["STOP", "PAUSE"])
        self.assertEqual(result["relation"], "conditional")

    def test_movement_verb_with_mod_is_move_distance(self) -> None:
        out = _logits("RETURN_HOME")
        result = decode_module.decode_sample(out, "avanza despacio", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "MOVE_DISTANCE")
        self.assertIn("slow", command["mods"])
        self.assertIsNone(command["magnitude"])
        self.assertEqual(result["status"], "accepted")

    def test_return_home_synonym(self) -> None:
        out = _logits("GOTO")
        _set_place(out, 0, "sala")
        result = decode_module.decode_sample(out, "volvé a casa", self.spec)
        self.assertEqual(result["commands"][0]["skill"], "RETURN_HOME")
        self.assertEqual(result["status"], "accepted")

    def test_stop_synonym(self) -> None:
        out = _logits("PAUSE")
        result = decode_module.decode_sample(out, "detenete", self.spec)
        self.assertEqual(result["commands"][0]["skill"], "STOP")
        self.assertEqual(result["status"], "accepted")

    def test_resume_synonym(self) -> None:
        out = _logits("STATUS")
        result = decode_module.decode_sample(out, "reanuda la marcha", self.spec)
        self.assertEqual(result["commands"][0]["skill"], "RESUME")
        self.assertEqual(result["status"], "accepted")

    def test_movement_keeps_direction_and_distance(self) -> None:
        out = _logits("RETURN_HOME", n_cmds=2)
        result = decode_module.decode_sample(
            out, "muévete 1.5 m hacia atrás", self.spec
        )
        self.assertEqual(result["n_cmds"], 1)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "MOVE_DISTANCE")
        self.assertEqual(command["distance_m"], 1.5)
        self.assertEqual(command["direction"], "backward")

    def test_patrol_places_come_from_the_phrase_without_duplicates(self) -> None:
        out = _logits("PATROL")
        _set_place(out, 0, "cocina")
        out["place2"][0][data_module.place_names().index("sala") + 1] = 6.0
        out["place3"][0][data_module.place_names().index("sala") + 1] = 6.0
        result = decode_module.decode_sample(
            out, "patrulla la cocina y la sala 3 veces", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["skill"], "PATROL")
        self.assertEqual(command["places"], ["cocina", "sala"])
        self.assertEqual(command["repetitions"], 3)

    def test_patrol_keeps_three_places(self) -> None:
        out = _logits("PATROL")
        result = decode_module.decode_sample(
            out, "patrulla el patio, la entrada y el comedor 5 veces", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["places"], ["patio", "entrada", "comedor"])
        self.assertEqual(command["repetitions"], 5)

    def test_turn_until_heading(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(out, "gira hasta mirar al norte", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "TURN_UNTIL")
        self.assertEqual(command["target"], "heading")
        self.assertEqual(command["heading"], "north")
        self.assertEqual(command["condition"], "until_heading")
        self.assertIsNone(command["place"])

    def test_turn_until_place(self) -> None:
        out = _logits("GOTO")
        _set_place(out, 0, None)
        result = decode_module.decode_sample(
            out, "gira hasta ver la cocina", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["skill"], "TURN_UNTIL")
        self.assertEqual(command["target"], "place")
        self.assertEqual(command["place"], "cocina")
        self.assertEqual(command["condition"], "until_place")

    def test_move_until_obstacle(self) -> None:
        out = _logits("MOVE_UNTIL")
        out["condition"][0][0] = 0.0
        out["condition"][0][data_module.CONDITIONS.index("until_place")] = 6.0
        _set_place(out, 0, "dormitorio")
        result = decode_module.decode_sample(
            out, "avanza hasta el obstáculo", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["skill"], "MOVE_UNTIL")
        self.assertEqual(command["target"], "obstacle")
        self.assertEqual(command["condition"], "until_obstacle")
        self.assertIsNone(command["place"])

    def test_angle_is_clamped_and_flagged(self) -> None:
        out = _logits("ROTATE")
        result = decode_module.decode_sample(
            out, "gira 200 grados a la izquierda", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["angle_deg"], 180.0)
        self.assertEqual(result["status"], "review")

    def test_turn_without_side_uses_positive_angle(self) -> None:
        # El corpus y el contrato usan el signo del ángulo como lado: positivo
        # es izquierda. «gira 90 grados» no es ambiguo para el modelo.
        out = _logits("ROTATE")
        result = decode_module.decode_sample(out, "gira 90 grados", self.spec)
        self.assertEqual(result["commands"][0]["angle_deg"], 90.0)
        self.assertEqual(result["status"], "accepted")

    def test_until_repair_keeps_mods(self) -> None:
        out = _logits("MOVE_UNTIL")
        result = decode_module.decode_sample(
            out, "camina hasta el baño con atención", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["skill"], "MOVE_UNTIL")
        self.assertEqual(command["place"], "bano")
        self.assertEqual(command["mods"], ["careful"])

    def test_patrol_imperative_conjugation_is_patrol(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(
            out, "recorra el jardín y la cocina tres veces", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["skill"], "PATROL")
        self.assertEqual(len(command["places"]), 2)
        self.assertEqual(result["status"], "accepted")

    def test_repetitions_are_clamped_and_flagged(self) -> None:
        out = _logits("PATROL")
        result = decode_module.decode_sample(out, "patrulla la sala 10 veces", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["repetitions"], 5)
        self.assertEqual(result["status"], "review")

    def test_ambiguous_destination_is_review(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(
            out, "ve a la cocina o al baño", self.spec
        )
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)
        self.assertEqual(result["commands"], [])

    def test_bare_movement_is_review(self) -> None:
        out = _logits("MOVE_DISTANCE")
        result = decode_module.decode_sample(out, "avanza", self.spec)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)

    def test_contradiction_is_stop(self) -> None:
        out = _logits("MOVE_DISTANCE")
        result = decode_module.decode_sample(
            out, "avanza y retrocede a la vez", self.spec
        )
        self.assertEqual(result["n_cmds"], 1)
        self.assertEqual(result["commands"][0]["skill"], "STOP")

    def test_dime_without_status_object_stays_out_of_scope(self) -> None:
        out = _logits("STATUS", intent="OUT_OF_SCOPE")
        result = decode_module.decode_sample(
            out, "dime un dato curioso", self.spec
        )
        self.assertEqual(result["status"], "out_of_scope")
        self.assertEqual(result["n_cmds"], 0)

    def test_resume_with_object_is_a_command(self) -> None:
        out = _logits("RESUME", intent="UNDERSPECIFIED")
        result = decode_module.decode_sample(out, "reanuda la marcha", self.spec)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["commands"][0]["skill"], "RESUME")

    def test_bare_siga_without_context_is_review(self) -> None:
        out = _logits("RESUME", intent="UNDERSPECIFIED")
        result = decode_module.decode_sample(out, "siga por favor", self.spec)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)

    def test_out_of_scope_is_not_a_goto(self) -> None:
        out = _logits("GOTO")
        _set_place(out, 0, "pasillo")
        result = decode_module.decode_sample(out, "apaga la luz del pasillo", self.spec)
        self.assertEqual(result["status"], "out_of_scope")
        self.assertEqual(result["n_cmds"], 0)
        self.assertEqual(result["commands"], [])

    def test_corrected_place_is_accepted(self) -> None:
        out = _logits("GOTO")
        _set_place(out, 0, None)
        result = decode_module.decode_sample(out, "ve a la cosina", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["place"], "cocina")
        self.assertEqual(result["status"], "accepted")

    def test_alternative_relation(self) -> None:
        out = _logits("GOTO", n_cmds=2)
        _set_place(out, 0, "pasillo")
        _set_skill(out, 1, "GOTO")
        _set_place(out, 1, "comedor")
        result = decode_module.decode_sample(
            out, "en vez de ir al pasillo, ve al comedor", self.spec
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "alternative")

    def test_conditional_relation(self) -> None:
        out = _logits("MOVE_DISTANCE", n_cmds=2)
        _set_skill(out, 1, "ROTATE")
        result = decode_module.decode_sample(
            out,
            "si hay viento, avanza 1 metro; cuando pare, gira 45 grados a la derecha",
            self.spec,
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "conditional")

    def test_corpus_conditional_with_si_no_fallback(self) -> None:
        # El corpus realiza dos condicionales encadenados: la segunda cláusula
        # empieza con «cuando», no con «si no». El «si no» de la primera no
        # puede convertir la relación en alternativa.
        out = _logits("STOP", n_cmds=2)
        _set_skill(out, 1, "ROTATE")
        result = decode_module.decode_sample(
            out,
            "si hay un obstáculo detente cuando lo superes rota noventa grados a la derecha",
            self.spec,
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "conditional")

    def test_alternative_needs_a_real_or(self) -> None:
        out = _logits("GOTO", n_cmds=2)
        _set_place(out, 0, "cocina")
        _set_skill(out, 1, "GOTO")
        _set_place(out, 1, "bano")
        result = decode_module.decode_sample(
            out, "ve a la cocina o ve al baño", self.spec
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "alternative")

    def test_alternative_survives_mas_o_menos(self) -> None:
        out = _logits("APPROACH", n_cmds=2)
        _set_place(out, 0, "cocina")
        _set_skill(out, 1, "RETREAT")
        result = decode_module.decode_sample(
            out,
            "acércate a la cocina con cuidado o retrocede más o menos",
            self.spec,
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "alternative")

    def test_conditional_starts_with_de_ser_posible(self) -> None:
        out = _logits("APPROACH", n_cmds=2)
        _set_place(out, 0, "dormitorio")
        _set_skill(out, 1, "GOTO")
        _set_place(out, 1, "bano")
        result = decode_module.decode_sample(
            out,
            "de ser posible, acércate al dormitorio si no ve al baño",
            self.spec,
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "conditional")

    def test_condition_and_command_split_by_comma(self) -> None:
        out = _logits("GOTO", n_cmds=2)
        _set_place(out, 0, "patio")
        _set_skill(out, 1, "GOTO")
        _set_place(out, 1, "bano")
        result = decode_module.decode_sample(
            out,
            "si es posible, llega al patio si no llega al baño",
            self.spec,
        )
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "conditional")

    def test_magnitude_all(self) -> None:
        out = _logits("MOVE_DISTANCE")
        out["magnitude"][0][0] = 0.0
        out["magnitude"][0][data_module.MAGNITUDES.index("little")] = 6.0
        result = decode_module.decode_sample(
            out, "avanza todo lo que puedas", self.spec
        )
        self.assertEqual(result["commands"][0]["magnitude"], "all")

    def test_approach_standoff_has_no_phantom_magnitude(self) -> None:
        out = _logits("APPROACH")
        _set_place(out, 0, "cocina")
        result = decode_module.decode_sample(
            out, "acércate a 0.5 m de la cocina", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["standoff_m"], 0.5)
        self.assertIsNone(command["magnitude"])


if __name__ == "__main__":
    unittest.main()


class TwoDestinationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        data_module.set_places(self.spec)

    def test_two_destinations_with_y_are_a_sequence(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(
            out, "ve al baño y la cocina", self.spec
        )
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "sequence")
        self.assertEqual(
            [command["skill"] for command in result["commands"]],
            ["GOTO", "GOTO"],
        )
        self.assertEqual(
            [command["place"] for command in result["commands"]],
            ["bano", "cocina"],
        )

    def test_two_destinations_with_o_stay_in_review(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(
            out, "ve al baño o la cocina", self.spec
        )
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)

    def test_two_destinations_with_luego_are_a_sequence(self) -> None:
        out = _logits("GOTO", n_cmds=2)
        _set_place(out, 0, "bano")
        _set_place(out, 1, "cocina")
        result = decode_module.decode_sample(
            out, "ve al baño y luego a la cocina", self.spec
        )
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "sequence")
        self.assertEqual(
            [command["place"] for command in result["commands"]],
            ["bano", "cocina"],
        )


class SitePlaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        data_module.set_places(self.spec)

    def test_declared_numbered_room_resolves(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(
            out, "muévete a la habitación 2", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["place"], "habitacion_2")
        self.assertEqual(result["status"], "accepted")

    def test_declared_place_alias_resolves(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(
            out, "ve al baño de arriba", self.spec
        )
        self.assertEqual(result["commands"][0]["place"], "bano")

    def test_undeclared_place_is_review(self) -> None:
        out = _logits("GOTO")
        result = decode_module.decode_sample(out, "anda al garaje", self.spec)
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)
