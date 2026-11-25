"""El segmentador de cláusulas: la interfaz entre el texto y el codificador.

Si parte mal, el modelo ve una cláusula distinta de la que vio al entrenar. Por
eso se prueba contra el test humano congelado y contra los casos ambiguos del
lenguaje: «y» de ruta de PATROL, «y» de modificador y coma sin conector.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import spec as spec_module  # noqa: E402
from model.decode import split_clauses  # noqa: E402


class SplitterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = spec_module.load()

    def test_patrol_route_is_one_command(self) -> None:
        self.assertEqual(
            len(split_clauses("patrulla la sala y el comedor", self.spec)), 1
        )
        self.assertEqual(
            len(split_clauses("recorre el baño y a continuación el patio", self.spec)), 1
        )

    def test_a_preposition_is_not_a_second_verb(self) -> None:
        # «para» es preposición en «avanza para atrás», no el STOP «pará».
        self.assertEqual(
            len(split_clauses("avanza para atras 5metros", self.spec)), 1
        )

    def test_modifier_and_is_not_a_command(self) -> None:
        self.assertEqual(
            len(split_clauses("avanza despacio y con cuidado", self.spec)), 1
        )

    def test_sequence_is_two_commands(self) -> None:
        clauses = split_clauses("ve a la cocina y después al baño", self.spec)
        self.assertEqual(len(clauses), 2)
        self.assertEqual(clauses[0], "ve a la cocina")
        self.assertEqual(clauses[1], "y despues al baño")

    def test_comma_separated_commands_are_split_by_the_second_verb(self) -> None:
        clauses = split_clauses(
            "avanza dos metros, gira 90 grados y vuelve al inicio", self.spec
        )
        self.assertEqual(len(clauses), 3)
        self.assertEqual(clauses[1], "gira 90 grados")

    def test_conditional_is_two_commands(self) -> None:
        clauses = split_clauses(
            "si puedes, ve a la oficina, si no vuelve al inicio", self.spec
        )
        self.assertEqual(len(clauses), 2)
        self.assertTrue(clauses[1].startswith("si no"))

    def test_every_multi_command_human_row_has_the_right_count(self) -> None:
        rows = [
            json.loads(line)
            for line in (ROOT / "data" / "human" / "test.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        broken = []
        for row in rows:
            if row["intent"] != "COMMAND" or row["structure"]["n_cmds"] < 2:
                continue
            clauses = split_clauses(row["text"], self.spec)
            if len(clauses) != row["structure"]["n_cmds"]:
                broken.append((row["text"], row["structure"]["n_cmds"], clauses))
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()
