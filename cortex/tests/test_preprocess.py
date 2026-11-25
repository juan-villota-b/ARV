"""Contrato del preprocesamiento de ruido humano.

Estas pruebas fijan las formas que el test ciego encontró: muletillas, voseo,
palabras cortadas, typos de verbo, typos de lugar y frases hechas.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import spec as spec_module  # noqa: E402
from model import preprocess as preprocess_module  # noqa: E402
from text import tokenize  # noqa: E402


class PreprocessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()

    def tokens(self, text: str) -> list[str]:
        return tokenize(preprocess_module.preprocess_text(text, self.spec))

    def test_fillers_and_cut_words_are_removed(self) -> None:
        self.assertEqual(self.tokens("che, andá pal baño"), ["anda", "al", "baño"])
        self.assertEqual(self.tokens("dale, andá a la cocina"), ["anda", "a", "la", "cocina"])
        self.assertEqual(self.tokens("oye, llévame pa la sala"), ["llevame", "a", "la", "sala"])

    def test_primero_is_a_connector_not_a_command(self) -> None:
        tokens = self.tokens("primero ve a la cocina, luego gira 90 grados a la izquierda")
        self.assertNotIn("primero", tokens)
        self.assertEqual(tokens[0], "ve")

    def test_verb_typos_are_corrected(self) -> None:
        self.assertEqual(self.tokens("avansaa 2m"), ["avanza", "2", "m"])
        self.assertEqual(self.tokens("retrocedee 1m"), ["retrocede", "1", "m"])
        self.assertEqual(self.tokens("muevte 1.5 m"), ["muevete", "1.5", "m"])
        self.assertEqual(self.tokens("bolve a casa"), ["vuelve", "a", "casa"])

    def test_place_typos_are_corrected(self) -> None:
        self.assertEqual(self.tokens("ve a la cocnia"), ["ve", "a", "la", "cocina"])
        self.assertEqual(self.tokens("anda al dormitroio"), ["anda", "al", "dormitorio"])

    def test_ronda_and_vuelta_become_patrol(self) -> None:
        self.assertEqual(self.tokens("haz una ronda por el pasillo"), ["patrulla", "el", "pasillo"])
        self.assertEqual(
            self.tokens("dale una vuelta por la sala"), ["patrulla", "la", "sala"]
        )


if __name__ == "__main__":
    unittest.main()
