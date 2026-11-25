"""Formas, presupuesto y binding por cláusula de la red v2."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from model.nets import CortexNet  # noqa: E402
from text import PAD_INDEX, SEQ_LEN, TURN_INDEX  # noqa: E402

VOCAB = 800
CHAR_VOCAB = 48
CHAR_LEN = 16
SLOTS = 3

EXPECTED = {
    "skill": (SLOTS, 13),
    "place": (SLOTS, 11),
    "place2": (SLOTS, 12),
    "place3": (SLOTS, 12),
    "mods": (SLOTS, 6),
    "condition": (SLOTS, 4),
    "magnitude": (SLOTS, 6),
    "distance": (SLOTS, 8),
    "angle": (SLOTS, 7),
    "direction": (SLOTS, 2),
    "standoff": (SLOTS, 5),
    "target": (SLOTS, 3),
    "heading": (SLOTS, 5),
    "repetitions": (SLOTS, 5),
    "n_cmds": (4,),
    "relation": (3,),
    "intent": (4,),
}


def build_model() -> CortexNet:
    torch.manual_seed(0)
    return CortexNet(vocab_size=VOCAB, char_vocab_size=CHAR_VOCAB)


def make_batch(batch: int = 1, lengths: list[int] | None = None):
    lengths = lengths or [SEQ_LEN] * batch
    tokens = torch.full((batch, SLOTS, SEQ_LEN), PAD_INDEX, dtype=torch.long)
    chars = torch.zeros((batch, SLOTS, SEQ_LEN, CHAR_LEN), dtype=torch.long)
    mask = torch.ones((batch, SLOTS), dtype=torch.float32)
    for row, length in enumerate(lengths):
        tail = min(length, SEQ_LEN)
        tokens[row, 0, SEQ_LEN - tail :] = torch.arange(3, 3 + tail) % VOCAB
        for clause in range(1, SLOTS):
            tokens[row, clause, SEQ_LEN - tail :] = torch.arange(11, 11 + tail) % VOCAB
        chars[row, 0, SEQ_LEN - tail :] = torch.randint(2, CHAR_VOCAB, (tail, CHAR_LEN))
        mask[row, min(SLOTS, max(1, length // 8)) :] = 0.0
    return tokens, chars, mask


class ShapeTests(unittest.TestCase):
    def test_every_head_has_the_contract_shape(self) -> None:
        model = build_model().eval()
        for lengths in ([SEQ_LEN], [SEQ_LEN, 12, 24]):
            tokens, chars, mask = make_batch(len(lengths), lengths)
            with torch.no_grad():
                out = model(tokens, chars, mask)
            self.assertEqual(set(out), set(EXPECTED))
            for key, tail in EXPECTED.items():
                self.assertEqual(tuple(out[key].shape), (len(lengths), *tail), key)

    def test_single_clause_slots_are_masked_by_labels_not_by_shapes(self) -> None:
        model = build_model().eval()
        tokens, chars, mask = make_batch(1, [SEQ_LEN])
        with torch.no_grad():
            out = model(tokens, chars, mask)
        self.assertEqual(tuple(out["skill"].shape), (1, SLOTS, 13))

    def test_a_wrong_window_is_rejected(self) -> None:
        model = build_model().eval()
        tokens = torch.zeros((1, 2, SEQ_LEN), dtype=torch.long)
        chars = torch.zeros((1, 2, SEQ_LEN, CHAR_LEN), dtype=torch.long)
        mask = torch.ones((1, 2), dtype=torch.float32)
        with self.assertRaises(ValueError):
            model(tokens, chars, mask)


class BindingTests(unittest.TestCase):
    def test_changing_one_clause_does_not_move_the_others(self) -> None:
        """El comando i se calcula solo con su cláusula: no hay fuga entre slots."""
        model = build_model().eval()
        tokens, chars, mask = make_batch(1)
        with torch.no_grad():
            base = model(tokens, chars, mask)
            tokens[0, 1] = (tokens[0, 1] + 7) % VOCAB
            chars[0, 1] = (chars[0, 1] + 3) % CHAR_VOCAB
            changed = model(tokens, chars, mask)
        torch.testing.assert_close(base["skill"][:, 0], changed["skill"][:, 0])
        torch.testing.assert_close(base["place"][:, 0], changed["place"][:, 0])
        self.assertFalse(torch.allclose(base["skill"][:, 1], changed["skill"][:, 1]))

    def test_characters_change_the_output_even_with_the_same_word_ids(self) -> None:
        """La rama de caracteres está viva: mismos tokens, otros caracteres."""
        model = build_model().eval()
        tokens, chars, mask = make_batch(1)
        with torch.no_grad():
            first = model(tokens, chars, mask)
            chars[0, 0, -1] = torch.randint(2, CHAR_VOCAB, (CHAR_LEN,))
            second = model(tokens, chars, mask)
        self.assertFalse(torch.allclose(first["skill"][:, 0], second["skill"][:, 0]))


class BudgetTests(unittest.TestCase):
    def test_stays_under_the_half_million_budget(self) -> None:
        model = build_model()
        self.assertLess(model.n_params, 500_000)
        self.assertLess(model.int8_kb, 500)

    def test_n_params_matches_the_sum_of_parameters(self) -> None:
        model = build_model()
        self.assertEqual(
            model.n_params, sum(parameter.numel() for parameter in model.parameters())
        )

    def test_condition_head_matches_the_data_table(self) -> None:
        from model import data

        self.assertEqual(build_model().head_out["condition"], len(data.CONDITIONS))

    def test_config_round_trip(self) -> None:
        model = build_model()
        clone = CortexNet.from_config(model.to_config())
        self.assertEqual(model.n_params, clone.n_params)


class TrainingTests(unittest.TestCase):
    def test_gradients_flow(self) -> None:
        model = build_model().train()
        tokens, chars, mask = make_batch(2, [SEQ_LEN, 20])
        out = model(tokens, chars, mask)
        sum(value.sum() for value in out.values()).backward()
        self.assertIsNotNone(model.token_embed.weight.grad)
        self.assertIsNotNone(model.char_embed.weight.grad)
        self.assertIsNotNone(model.convs[0].weight.grad)

    def test_seed_makes_two_constructions_identical(self) -> None:
        first = build_model().eval()
        second = build_model().eval()
        tokens, chars, mask = make_batch(1)
        with torch.no_grad():
            a = first(tokens, chars, mask)["skill"]
            b = second(tokens, chars, mask)["skill"]
        torch.testing.assert_close(a, b)

    def test_turn_separator_is_pooled_out(self) -> None:
        """El contexto antes de <turn> no entra al vector de la cláusula."""
        model = build_model().eval()
        tokens, chars, mask = make_batch(1)
        tokens[0, 0, 10] = TURN_INDEX
        with torch.no_grad():
            base = model(tokens, chars, mask)
            tokens[0, 0, 5] = (tokens[0, 0, 5] + 13) % VOCAB
            changed = model(tokens, chars, mask)
        torch.testing.assert_close(base["skill"][:, 0], changed["skill"][:, 0])


if __name__ == "__main__":
    unittest.main()
