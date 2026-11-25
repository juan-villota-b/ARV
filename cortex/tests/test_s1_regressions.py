"""Regresiones de los S1 de la auditoría de v4-lite.

Cada prueba representa una frase que ejecutaba una acción equivocada o que el
decode arruinaba. Las pruebas puras (preprocesamiento, sitio, medidas y gates)
corren sin pesos; las de extremo a extremo usan la corrida congelada y se
saltan si no está.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402
from model import predict as predict_module  # noqa: E402
from model import site as site_module  # noqa: E402
from model.preprocess import preprocess_text  # noqa: E402

RUN = ROOT / "runs" / "cortex-v4-lite"


class PureRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()
        data_module.set_places(self.spec)

    def test_date_la_vuelta_is_a_turn(self) -> None:
        text = preprocess_text("date la vuelta", self.spec)
        self.assertEqual(text, "gira 180 grados")
        self.assertEqual(
            decode_module.split_command_clauses(text, self.spec),
            ["gira 180 grados"],
        )
        self.assertEqual(
            preprocess_text("date media vuelta", self.spec), "gira 180 grados"
        )

    def test_numbered_room_is_not_the_generic_room(self) -> None:
        site = site_module.load_default()
        self.assertIsNone(site.match("andá a la habitación 5"))
        self.assertEqual(site.match("andá a la habitación 2"), "habitacion_2")
        self.assertEqual(
            decode_module._numeric_place_candidate(
                "andá a la habitación 5", self.spec
            ),
            "habitacion 5",
        )
        self.assertIsNone(
            decode_module._numeric_place_candidate(
                "andá a la habitación 2", self.spec
            )
        )

    def test_compound_measure_expressions(self) -> None:
        cases = {
            "avanza metro y medio": 1.5,
            "avanza tres metros y medio": 3.5,
            "retrocede 50 centimetros": 0.5,
            "avanza dos metros": 2.0,
            "avanza medio metro": 0.5,
            "avanza un metro y medio": 1.5,
        }
        for clause, expected in cases.items():
            with self.subTest(clause=clause):
                self.assertEqual(
                    decode_module._surface_slots(clause, self.spec)["distance"],
                    expected,
                )

    def test_state_condition_is_not_a_hedge(self) -> None:
        self.assertTrue(
            decode_module._has_state_condition("si hay un obstáculo, gira 90 grados")
        )
        self.assertTrue(
            decode_module._has_state_condition("cuando llegues a la cocina, gira")
        )
        self.assertFalse(
            decode_module._has_state_condition("si puedes, ve a la oficina")
        )
        self.assertFalse(
            decode_module._has_state_condition("si es posible, llegue al patio")
        )

    def test_patrol_needs_a_named_place(self) -> None:
        self.assertFalse(decode_module._patrol_grounded("recorré la casa", self.spec))
        self.assertTrue(
            decode_module._patrol_grounded("patrullá la sala y el comedor", self.spec)
        )
        self.assertTrue(
            decode_module._patrol_grounded("date una vuelta por el pasillo", self.spec)
        )


@unittest.skipUnless(RUN.exists(), "requiere runs/cortex-v4-lite")
class EndToEndRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        (
            cls.model,
            cls.vocab,
            cls.char_vocab,
            _config,
            cls.spec,
        ) = predict_module.load_run(RUN)
        cls.vocab_index = data_module.vocab_index_of(cls.vocab)
        cls.char_index = data_module.vocab_index_of(cls.char_vocab)
        metrics = json.loads((RUN / "metrics.json").read_text(encoding="utf-8"))
        cls.temperatures = metrics["temperatures"]
        cls.thresholds = metrics["thresholds"]

    def infer(self, text: str, prev: str | None = None) -> dict:
        result = predict_module.predict_one(
            self.model,
            text,
            prev,
            self.vocab_index,
            self.char_index,
            self.spec,
            temperatures=self.temperatures,
            thresholds=self.thresholds,
        )
        result.pop("_latency_ms", None)
        return result

    def test_date_la_vuelta_emits_one_turn(self) -> None:
        result = self.infer("date la vuelta")
        self.assertEqual(result["n_cmds"], 1)
        self.assertEqual([command["skill"] for command in result["commands"]], ["ROTATE"])
        self.assertEqual(result["commands"][0]["angle_deg"], 180.0)

    def test_undeclared_numbered_room_is_review(self) -> None:
        self.assertEqual(self.infer("andá a la habitación 5")["status"], "review")

    def test_patrol_without_named_place_is_review(self) -> None:
        result = self.infer("recorré la casa tres veces")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)

    def test_compound_measures_end_to_end(self) -> None:
        self.assertEqual(
            self.infer("avanzá metro y medio")["commands"][0]["distance_m"], 1.5
        )
        self.assertEqual(
            self.infer("avanzá tres metros y medio")["commands"][0]["distance_m"], 3.5
        )
        retreat = self.infer("retrocedé 50 centimetros")["commands"][0]
        self.assertEqual(retreat["skill"], "RETREAT")
        self.assertEqual(retreat["distance_m"], 0.5)

    def test_bare_repeat_is_review(self) -> None:
        result = self.infer("otra vez", prev="avanzá dos metros")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)

    def test_state_condition_with_one_command_is_review(self) -> None:
        result = self.infer("si hay un obstáculo, gira 90 grados")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["n_cmds"], 0)

    def test_hedge_condition_still_runs(self) -> None:
        result = self.infer("si puedes, ve a la oficina")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["commands"][0]["place"], "oficina")

    def test_valid_patrol_still_runs(self) -> None:
        result = self.infer("patrullá la sala y el comedor")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["commands"][0]["places"], ["sala", "comedor"])


if __name__ == "__main__":
    unittest.main()
