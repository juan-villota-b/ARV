"""El test humano tiene que estar fuera del corpus, no solo en otro archivo.

Si una frase del test humano aparece en train, el número de generalización es
falso. Esta prueba construye una fila válida, la marca como texto humano y
verifica que el oráculo la descarte.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import build as build_module  # noqa: E402
from corpus import realize as realize_module  # noqa: E402
from corpus import spec as spec_module  # noqa: E402


class HumanExclusionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = spec_module.load()
        structure = realize_module.Structure(
            "COMMAND", 1, None, (realize_module.Command("GOTO", place="cocina"),)
        )
        text = realize_module.realize(cls.spec, structure, "neutral", 0)
        cls.row = build_module._row(
            text, "COMMAND", structure, "train", "grammar", "single:GOTO", "neutral"
        )

    def test_a_human_text_is_removed_from_the_corpus(self) -> None:
        text = self.row["text"]
        accepted, report = build_module.finalize(
            [self.row], self.spec, build_module.DEFAULT_CONFIG, {text}
        )
        self.assertEqual(accepted, [])
        self.assertEqual(report["human_overlap_rows"], 1)

    def test_a_human_text_used_as_previous_turn_is_also_removed(self) -> None:
        row = dict(self.row)
        row["prev"] = "retrocede medio metro"
        accepted, report = build_module.finalize(
            [row], self.spec, build_module.DEFAULT_CONFIG, {"retrocede medio metro"}
        )
        self.assertEqual(accepted, [])
        self.assertEqual(report["human_overlap_rows"], 1)

    def test_without_the_overlap_the_row_survives(self) -> None:
        accepted, report = build_module.finalize(
            [self.row], self.spec, build_module.DEFAULT_CONFIG, set()
        )
        self.assertEqual(len(accepted), 1)
        self.assertEqual(report["human_overlap_rows"], 0)

    def test_report_declares_the_text_and_noncommand_crossings(self) -> None:
        _accepted, report = build_module.finalize(
            [self.row], self.spec, build_module.DEFAULT_CONFIG, set()
        )
        for key in (
            "structure_crossing_splits",
            "noncommand_structure_crossing",
            "text_crossing_splits",
            "plain_text_crossing_splits",
            "ellipsis_text_crossing_splits",
            "human_overlap_rows",
        ):
            self.assertIn(key, report)


if __name__ == "__main__":
    unittest.main()
