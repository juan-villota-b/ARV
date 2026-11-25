"""Contrato del texto: normalización, offsets, vocabulario y relleno.

Estas pruebas fijan la parte del pipeline que no depende del dominio: si
alguna cambia, cambia el vocabulario del modelo y todo lo entrenado miente.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import text


class TokenSpanTests(unittest.TestCase):
    def test_offsets_reconstruct_the_original_substring(self) -> None:
        cases = [
            "Sube el MOTOR al cuarenta",
            "¿Qué temperatura hace?",
            "apaga la lámpara",
            "el niño pingüino",
            "ponlo al 40%",
            "   espacios   de   sobra   ",
            "déjalo así",
        ]
        for case in cases:
            spans = text.tokenize_spans(case)
            self.assertEqual([token for token, _, _ in spans], text.tokenize(case))
            for token, start, end in spans:
                # `normalize` rodea el porcentaje de espacios para separarlo;
                # el token en sí no lleva espacios.
                folded = text.normalize(case[start:end]).strip()
                self.assertEqual(folded, token, case)
                self.assertNotIn(" ", token)

    def test_accents_fold_without_moving_offsets(self) -> None:
        spans = text.tokenize_spans("lámpara")
        self.assertEqual(spans, [("lampara", 0, 7)])

    def test_enye_is_preserved(self) -> None:
        self.assertEqual(text.tokenize("niño"), ["niño"])

    def test_punctuation_separates_tokens(self) -> None:
        self.assertEqual(text.tokenize("¿Qué temperatura hace?"), ["que", "temperatura", "hace"])
        self.assertEqual(text.tokenize("pingüino"), ["pinguino"])

    def test_a_digit_glued_to_a_unit_is_split(self) -> None:
        # "2m" y "2 m" tienen que producir los mismos tokens; si no, la misma
        # cantidad escrita de dos formas es una palabra distinta para el modelo.
        self.assertEqual(text.tokenize("avanza 2m"), text.tokenize("avanza 2 m"))
        self.assertEqual(text.tokenize("avanza 2m"), ["avanza", "2", "m"])

    def test_decimals_are_one_token(self) -> None:
        self.assertEqual(text.tokenize("avanza 2.5 m"), ["avanza", "2.5", "m"])
        self.assertEqual(text.tokenize("avanza 2,5 m"), ["avanza", "2,5", "m"])
        self.assertEqual(text.tokenize("45.5 grados"), ["45.5", "grados"])

    def test_percent_is_part_of_the_value(self) -> None:
        self.assertEqual(text.tokenize("60 %"), ["60", "%"])
        self.assertEqual(text.tokenize("60%"), ["60", "%"])
        self.assertEqual(text.tokenize("60 %"), ["60", "%"])
        self.assertEqual(text.tokenize_spans("60%"), [("60", 0, 2), ("%", 2, 3)])
        self.assertEqual(text.tokenize_spans("60 %"), [("60", 0, 2), ("%", 3, 4)])

    def test_astral_character_counts_one_code_point(self) -> None:
        spans = text.tokenize_spans("😀 motor")
        self.assertEqual(spans, [("motor", 2, 7)])


class VocabularyTests(unittest.TestCase):
    def test_reserved_indices(self) -> None:
        vocab, coverage = text.build_vocab_coverage([["a", "b", "a"]], coverage=0.5)
        self.assertEqual(vocab[0], text.UNK)
        self.assertEqual(vocab[1], text.PAD)
        self.assertEqual(text.UNK_INDEX, 0)
        self.assertEqual(text.PAD_INDEX, 1)
        self.assertGreaterEqual(coverage, 0.5)

    def test_mandatory_words_survive_the_cutoff(self) -> None:
        tokens = ["motor"] * 100 + ["no"] * 1 + ["raro"] * 1
        vocab, _ = text.build_vocab_coverage([tokens], coverage=0.95, mandatory={"no"})
        self.assertIn("no", vocab)
        self.assertNotIn("raro", vocab)

    def test_ties_at_the_cutoff_enter_together(self) -> None:
        tokens = ["a"] * 50 + ["b"] * 25 + ["c"] * 25
        vocab, coverage = text.build_vocab_coverage([tokens], coverage=0.75)
        self.assertEqual(vocab, ["<unk>", "<pad>", "a", "b", "c"])
        self.assertGreaterEqual(coverage, 0.75)


class PaddingTests(unittest.TestCase):
    def test_left_padding_keeps_the_last_token_real(self) -> None:
        tokens = ["sube", "el", "motor"]
        padded = text.pad_left_tokens(tokens, 6)
        self.assertEqual(padded, ["<pad>", "<pad>", "<pad>", "sube", "el", "motor"])

    def test_tail_truncation_keeps_the_head(self) -> None:
        tokens = ["uno", "dos", "tres", "cuatro"]
        self.assertEqual(text.pad_left_tokens(tokens, 2), ["uno", "dos"])

    def test_encode_uses_unk_and_pad_indices(self) -> None:
        vocab_index = {"<unk>": 0, "<pad>": 1, "motor": 2}
        encoded = text.encode("motor desconocido", vocab_index, 4)
        self.assertEqual(encoded, [1, 1, 2, 0])

    def test_p95_is_nearest_rank(self) -> None:
        self.assertEqual(text.seq_len_p95(list(range(1, 21))), 19)
        self.assertEqual(text.seq_len_p95([5]), 5)


if __name__ == "__main__":
    unittest.main()
