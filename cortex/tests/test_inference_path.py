"""La consola y la evaluación tienen que producir la misma salida.

El bug de v4 era que `repl.answer` preprocesaba y segmentaba por su cuenta,
mientras `evaluate_split` codificaba las cláusulas crudas del corpus. El mismo
texto podía dar dos resultados. Este test compara las dos rutas sobre las 99
filas del test humano.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402
from model import predict as predict_module  # noqa: E402

RUN = ROOT / "runs" / "cortex-v4-lite"
HUMAN = ROOT / "data" / "human" / "test.jsonl"


@unittest.skipUnless(RUN.exists(), "requiere runs/cortex-v4-lite")
class InferencePathTests(unittest.TestCase):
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
        cls.rows = [
            json.loads(line)
            for line in HUMAN.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_human_rows_match_between_paths(self) -> None:
        batched, _, _, _ = predict_module.predict_batch(
            self.model,
            self.rows,
            self.vocab_index,
            self.char_index,
            self.spec,
            temperatures=self.temperatures,
            thresholds=self.thresholds,
        )
        for row, expected in zip(self.rows, batched, strict=True):
            single = predict_module.predict_one(
                self.model,
                row["text"],
                row.get("prev"),
                self.vocab_index,
                self.char_index,
                self.spec,
                temperatures=self.temperatures,
                thresholds=self.thresholds,
            )
            single.pop("_latency_ms", None)
            self.assertEqual(single["status"], expected["status"], row["text"])
            self.assertEqual(single["n_cmds"], expected["n_cmds"], row["text"])
            self.assertEqual(single["relation"], expected["relation"], row["text"])
            self.assertEqual(
                len(single["commands"]), len(expected["commands"]), row["text"]
            )
            for single_command, batched_command in zip(
                single["commands"], expected["commands"], strict=False
            ):
                self.assertTrue(
                    decode_module.command_matches(single_command, batched_command),
                    row["text"],
                )


if __name__ == "__main__":
    unittest.main()
