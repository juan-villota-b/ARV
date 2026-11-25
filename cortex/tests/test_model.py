"""Contrato de datos y decode: ventanas, máscaras y JSON de salida."""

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


def goto_row(place: str = "cocina") -> dict:
    return {
        "text": f"ve a la {place}",
        "prev": None,
        "intent": "COMMAND",
        "status": "accepted",
        "structure": {
            "n_cmds": 1,
            "relation": None,
            "commands": [
                {
                    "skill": "GOTO",
                    "place": place,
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
                }
            ],
        },
    }


class VocabularyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        self.rows = [goto_row(), goto_row("bano")]
        self.char_vocab = data_module.build_char_vocab(self.rows)
        self.char_index = data_module.vocab_index_of(self.char_vocab)

    def test_special_tokens_come_first(self) -> None:
        vocab = data_module.build_vocab(self.rows, self.spec)
        self.assertEqual(vocab[:3], ["<unk>", "<pad>", "<turn>"])

    def test_place_names_survive_the_cut(self) -> None:
        vocab = data_module.build_vocab(self.rows, self.spec)
        for place in ("cocina", "bano", "comedor"):
            self.assertIn(place, vocab)

    def test_window_is_left_padded_and_fixed(self) -> None:
        vocab = data_module.build_vocab(self.rows, self.spec)
        index = data_module.vocab_index_of(vocab)
        tokens, _chars, _mask = data_module.encode_row(
            self.rows[0], index, self.char_index
        )
        window = tokens[0]
        self.assertEqual(len(window), 32)
        self.assertEqual(window[-1], index["cocina"])
        self.assertTrue(all(token == 1 for token in window[:-4]))

    def test_previous_turn_adds_separator(self) -> None:
        vocab = data_module.build_vocab(self.rows, self.spec)
        index = data_module.vocab_index_of(vocab)
        row = dict(self.rows[0], prev="anda al bano")
        tokens, _chars, _mask = data_module.encode_row(row, index, self.char_index)
        window = tokens[0]
        self.assertIn(index["<turn>"], window)
        self.assertLess(window.index(index["<turn>"]), window.index(index["cocina"]))


class LabelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        data_module.set_places(self.spec)

    def test_single_command_masks_unused_slots(self) -> None:
        labels = data_module.encode_labels(goto_row(), self.spec)
        self.assertEqual(labels["n_cmds"], 1)
        self.assertEqual(labels["slots"]["skill"][0], data_module.SKILLS.index("GOTO"))
        self.assertEqual(labels["slots"]["skill"][1], data_module.IGNORE)
        self.assertEqual(labels["slots"]["condition"][0], 0)

    def test_optional_heads_supervise_the_none_class(self) -> None:
        row = goto_row()
        row["structure"]["commands"][0]["skill"] = "MOVE_DISTANCE"
        row["structure"]["commands"][0]["place"] = None
        labels = data_module.encode_labels(row, self.spec)
        # MOVE_DISTANCE acepta magnitud: la cabeza aprende "ninguno" cuando no
        # hay magnitud, en vez de quedar sin supervisión.
        self.assertEqual(labels["slots"]["magnitude"][0], 0)
        self.assertEqual(labels["slots"]["distance"][0], 0)

    def test_out_of_table_distance_is_masked(self) -> None:
        # 2.5 m no está en la tabla cerrada de la cabeza de distancia. El valor
        # exacto lo emite el parser de superficie; la cabeza se enmascara para
        # no aprender un valor equivocado.
        row = goto_row()
        row["structure"]["commands"] = [
            {
                "skill": "MOVE_DISTANCE",
                "place": None,
                "places": [],
                "distance_m": 2.5,
                "angle_deg": None,
                "direction": "forward",
                "standoff_m": None,
                "magnitude": None,
                "condition": "none",
                "target": None,
                "heading": None,
                "repetitions": None,
                "mods": [],
            }
        ]
        labels = data_module.encode_labels(row, self.spec)
        self.assertEqual(labels["slots"]["distance"][0], data_module.IGNORE)

    def test_patrol_route_uses_three_place_slots(self) -> None:
        row = goto_row()
        row["structure"]["commands"] = [
            {
                "skill": "PATROL",
                "place": None,
                "places": ["sala", "comedor"],
                "distance_m": None,
                "angle_deg": None,
                "direction": None,
                "standoff_m": None,
                "magnitude": None,
                "condition": "none",
                "target": None,
                "heading": None,
                "repetitions": 2,
                "mods": [],
            }
        ]
        labels = data_module.encode_labels(row, self.spec)
        self.assertEqual(labels["slots"]["place"][0], data_module.place_names().index("sala"))
        self.assertEqual(labels["slots"]["place2"][0], data_module.place_names().index("comedor") + 1)
        self.assertEqual(labels["slots"]["place3"][0], 0)
        self.assertEqual(labels["slots"]["repetitions"][0], data_module.REPETITIONS.index(2))


class DecodeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        data_module.set_places(self.spec)

    def _logits(self, skill: str, n_cmds: int = 1) -> dict:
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
        out["n_cmds"] = torch.full((len(range(4)),), -4.0)
        out["n_cmds"][n_cmds] = 4.0
        out["relation"] = torch.zeros(len(data_module.RELATIONS))
        out["intent"] = torch.full((len(data_module.INTENTS),), -4.0)
        out["intent"][data_module.INTENTS.index("COMMAND")] = 4.0
        out["skill"][0][data_module.SKILLS.index(skill)] = 6.0
        out["condition"][0][0] = 6.0
        out["magnitude"][0][0] = 6.0
        out["distance"][0][0] = 6.0
        out["angle"][0][0] = 6.0
        out["standoff"][0][0] = 6.0
        out["repetitions"][0][0] = 6.0
        return out

    def test_goto_produces_the_contract_envelope(self) -> None:
        out = self._logits("GOTO")
        out["place"][0][data_module.place_names().index("cocina")] = 6.0
        result = decode_module.decode_sample(out, "ve a la cocina", self.spec)
        self.assertEqual(
            set(result),
            {"contract_version", "status", "noul", "n_cmds", "relation", "commands", "model"},
        )
        self.assertEqual(result["n_cmds"], 1)
        self.assertEqual(result["commands"][0]["skill"], "GOTO")
        self.assertEqual(result["commands"][0]["place"], "cocina")
        self.assertIn(result["status"], {"accepted", "review"})

    def test_out_of_scope_has_no_commands(self) -> None:
        out = self._logits("GOTO")
        out["intent"] = torch.full((len(data_module.INTENTS),), -4.0)
        out["intent"][data_module.INTENTS.index("OUT_OF_SCOPE")] = 6.0
        result = decode_module.decode_sample(out, "cuéntame un chiste", self.spec)
        self.assertEqual(result["status"], "out_of_scope")
        self.assertEqual(result["n_cmds"], 0)
        self.assertEqual(result["commands"], [])

    def test_unknown_place_is_safe_review(self) -> None:
        out = self._logits("GOTO")
        out["place"][0][len(data_module.place_names())] = 6.0
        result = decode_module.decode_sample(out, "anda al garaje", self.spec)
        # Un lugar que no existe en el sitio no se ejecuta: review sin acciones.
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)
        self.assertEqual(result["commands"], [])

    def test_retreat_verb_overrides_a_wrong_skill_head(self) -> None:
        out = self._logits("MOVE_DISTANCE")
        out["distance"][0][0] = 0.0
        out["distance"][0][data_module.DISTANCES.index(0.5)] = 6.0
        out["direction"][0][0] = 6.0
        result = decode_module.decode_sample(out, "retrocede medio metro", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "RETREAT")
        self.assertEqual(command["distance_m"], 0.5)

    def test_turn_until_heading_never_carries_a_place(self) -> None:
        out = self._logits("TURN_UNTIL")
        out["condition"][0][0] = 0.0
        out["condition"][0][data_module.CONDITIONS.index("until_heading")] = 6.0
        out["heading"][0][data_module.HEADINGS.index("north")] = 6.0
        result = decode_module.decode_sample(out, "gira hasta mirar el norte", self.spec)
        command = result["commands"][0]
        self.assertIsNone(command["place"])
        self.assertEqual(command["heading"], "north")
        self.assertEqual(command["target"], "heading")

    def _two_slots(self, first: str, second: str) -> dict:
        out = self._logits(first, n_cmds=2)
        out["skill"][0] = torch.zeros(len(data_module.SKILLS))
        out["skill"][0][data_module.SKILLS.index(first)] = 6.0
        out["skill"][1][data_module.SKILLS.index(second)] = 6.0
        return out

    def test_multi_command_retreat_does_not_turn_the_first_move(self) -> None:
        out = self._two_slots("MOVE_DISTANCE", "MOVE_DISTANCE")
        out["distance"][0][0] = 0.0
        out["distance"][0][data_module.DISTANCES.index(1.0)] = 6.0
        out["direction"][0][0] = 6.0
        result = decode_module.decode_sample(
            out, "avanza un metro y retrocede medio metro", self.spec
        )
        self.assertEqual(result["commands"][0]["skill"], "MOVE_DISTANCE")
        self.assertEqual(result["commands"][0]["direction"], "forward")
        self.assertEqual(result["commands"][1]["skill"], "RETREAT")

    def test_unknown_place_after_a_known_one_is_flagged(self) -> None:
        out = self._two_slots("GOTO", "GOTO")
        out["place"][0][data_module.place_names().index("cocina")] = 6.0
        out["place"][1][data_module.place_names().index("pasillo")] = 6.0
        result = decode_module.decode_sample(
            out, "ve a la cocina y anda al garaje", self.spec
        )
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["commands"][-1]["place"], "garaje")

    def test_unknown_place_after_a_heading_is_flagged(self) -> None:
        out = self._two_slots("TURN_UNTIL", "GOTO")
        out["condition"][0][0] = 0.0
        out["condition"][0][data_module.CONDITIONS.index("until_heading")] = 6.0
        out["heading"][0][data_module.HEADINGS.index("north")] = 6.0
        out["place"][1][data_module.place_names().index("pasillo")] = 6.0
        result = decode_module.decode_sample(
            out, "gira hasta mirar al norte y ve al garaje", self.spec
        )
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["commands"][-1]["place"], "garaje")

    def test_a_digit_distance_not_in_the_lexicon_is_understood(self) -> None:
        out = self._logits("RETURN_HOME")
        out["skill"][0] = torch.zeros(len(data_module.SKILLS))
        out["skill"][0][data_module.SKILLS.index("RETURN_HOME")] = 6.0
        result = decode_module.decode_sample(out, "avanza 4 m", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "MOVE_DISTANCE")
        self.assertEqual(command["distance_m"], 4.0)
        self.assertIsNone(command["magnitude"])

    def test_a_long_retreat_becomes_a_backward_move(self) -> None:
        out = self._logits("RETREAT")
        result = decode_module.decode_sample(out, "retrocede 4 metros", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "MOVE_DISTANCE")
        self.assertEqual(command["distance_m"], 4.0)
        self.assertEqual(command["direction"], "backward")

    def test_a_distance_over_the_contract_is_clamped_and_flagged(self) -> None:
        out = self._logits("MOVE_DISTANCE")
        result = decode_module.decode_sample(out, "avanza 6 m", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["distance_m"], 5.0)
        self.assertEqual(result["status"], "review")

    def test_a_decimal_distance_is_understood(self) -> None:
        out = self._logits("MOVE_DISTANCE")
        result = decode_module.decode_sample(out, "avanza 2.5 m", self.spec)
        self.assertEqual(result["commands"][0]["distance_m"], 2.5)
        self.assertIsNone(result["commands"][0]["magnitude"])

    def test_a_decimal_angle_keeps_the_side(self) -> None:
        out = self._logits("ROTATE")
        result = decode_module.decode_sample(
            out, "gira 45.5 grados a la derecha", self.spec
        )
        self.assertEqual(result["commands"][0]["angle_deg"], -45.5)

    def test_a_decimal_standoff_for_approach(self) -> None:
        out = self._logits("APPROACH")
        out["place"][0][data_module.place_names().index("cocina")] = 6.0
        result = decode_module.decode_sample(
            out, "acércate a 0.5 m de la cocina", self.spec
        )
        command = result["commands"][0]
        self.assertEqual(command["place"], "cocina")
        self.assertEqual(command["standoff_m"], 0.5)

    def test_a_quantity_and_a_magnitude_never_coexist(self) -> None:
        out = self._logits("MOVE_DISTANCE")
        out["distance"][0][0] = 0.0
        out["distance"][0][data_module.DISTANCES.index(2.0)] = 6.0
        out["direction"][0][0] = 6.0
        out["magnitude"][0][0] = 0.0
        out["magnitude"][0][data_module.MAGNITUDES.index("plenty")] = 6.0
        result = decode_module.decode_sample(out, "avanza 2 m", self.spec)
        command = result["commands"][0]
        self.assertEqual(command["distance_m"], 2.0)
        self.assertIsNone(command["magnitude"])

    def test_misspelled_place_is_corrected_to_the_nearest_known_one(self) -> None:
        out = self._logits("GOTO")
        out["place"][0] = torch.full((len(data_module.place_names()) + 1,), -4.0)
        out["place"][0][len(data_module.place_names())] = 6.0
        result = decode_module.decode_sample(out, "ve al dorimitorio", self.spec)
        self.assertEqual(result["commands"][0]["place"], "dormitorio")
        # La corrección es inequívoca: el contenido es correcto y no hay que
        # mandarlo a revisión por un typo. Un lugar realmente desconocido
        # («garaje») sigue en review.
        self.assertEqual(result["status"], "accepted")

    def test_a_word_that_is_not_close_is_not_forced_into_a_place(self) -> None:
        out = self._logits("GOTO")
        out["place"][0] = torch.full((len(data_module.place_names()) + 1,), -4.0)
        out["place"][0][len(data_module.place_names())] = 6.0
        result = decode_module.decode_sample(out, "ve al garaje", self.spec)
        self.assertEqual(result["n_cmds"], 0)
        self.assertEqual(result["commands"], [])
        self.assertEqual(result["status"], "review")

    def test_unknown_place_in_a_second_command_is_flagged(self) -> None:
        out = self._logits("MOVE_DISTANCE", n_cmds=2)
        result = decode_module.decode_sample(
            out, "avanza dos metros y ve al garaje", self.spec
        )
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["commands"][-1]["skill"], "GOTO")
        self.assertEqual(result["commands"][-1]["place"], "garaje")

    def test_structure_matches_distinguishes_rejection_from_out_of_scope(self) -> None:
        gold = {"status": "rejected", "n_cmds": 0, "relation": None, "commands": []}
        predicted = {"status": "out_of_scope", "n_cmds": 0, "relation": None, "commands": []}
        self.assertFalse(decode_module.structure_matches(predicted, gold))

    def test_structure_matches_itself(self) -> None:
        out = self._logits("GOTO")
        out["place"][0][data_module.place_names().index("cocina")] = 6.0
        predicted = decode_module.decode_sample(out, "ve a la cocina", self.spec)
        gold = decode_module.structure_from_row(goto_row())
        self.assertTrue(decode_module.structure_matches(predicted, gold))


if __name__ == "__main__":
    unittest.main()


class ThresholdCalibrationTests(unittest.TestCase):
    def test_accept_threshold_keeps_precision_target(self) -> None:
        from model import evaluate as evaluate_module

        confidences = [0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55, 0.5]
        correct = [1, 1, 1, 0, 1, 0, 0, 0, 0, 0]
        thresholds = evaluate_module.suggest_thresholds(confidences, correct)
        # Aceptar hasta 0,85 deja 3/3 aciertos; sumar 0,80 baja a 3/4.
        self.assertAlmostEqual(thresholds["accept"], 0.85, places=4)
        self.assertLessEqual(thresholds["review"], thresholds["accept"])
        self.assertAlmostEqual(thresholds["review"], 0.75, places=4)
