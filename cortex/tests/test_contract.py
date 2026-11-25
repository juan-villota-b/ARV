"""El contrato y el test humano, verificados como artefactos.

Un JSON de salida que no coincide con `contract.json` es un bug silencioso: ARV
lo parsea y recibe `undefined`. Estas pruebas comparan las claves emitidas contra
las declaradas, y validan cada fila del test humano contra el esquema.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import oracle  # noqa: E402
from corpus import realize as realize_module  # noqa: E402
from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import decode as decode_module  # noqa: E402

CONTRACT = json.loads((ROOT / "contract" / "contract.json").read_text(encoding="utf-8"))


def fake_output(place_index: int = 0) -> dict[str, torch.Tensor]:
    sizes = {
        "skill": len(data_module.SKILLS),
        "place": len(data_module.place_names()) + 1,
        "place2": len(data_module.place_names()) + 2,
        "place3": len(data_module.place_names()) + 2,
        "condition": len(data_module.CONDITIONS),
        "magnitude": len(data_module.MAGNITUDES),
        "distance": len(data_module.DISTANCES),
        "angle": len(data_module.ANGLES),
        "direction": 2,
        "standoff": len(data_module.STANDOFFS),
        "target": len(data_module.TARGETS),
        "heading": len(data_module.HEADINGS),
        "repetitions": len(data_module.REPETITIONS),
    }
    out = {name: torch.zeros((3, size)) for name, size in sizes.items()}
    out["mods"] = torch.full((3, len(data_module.MODS)), -4.0)
    out["n_cmds"] = torch.full((4,), -4.0)
    out["n_cmds"][1] = 4.0
    out["relation"] = torch.zeros(len(data_module.RELATIONS))
    out["intent"] = torch.full((len(data_module.INTENTS),), -4.0)
    out["intent"][data_module.INTENTS.index("COMMAND")] = 4.0
    out["skill"][0][data_module.SKILLS.index("GOTO")] = 6.0
    out["place"][0][place_index] = 6.0
    out["condition"][0][0] = 6.0
    out["magnitude"][0][0] = 6.0
    out["distance"][0][0] = 6.0
    out["angle"][0][0] = 6.0
    out["standoff"][0][0] = 6.0
    out["repetitions"][0][0] = 6.0
    return out


class ContractShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = spec_module.load()
        data_module.set_places(cls.spec)
        cls.result = decode_module.decode_sample(
            fake_output(), "ve a la cocina", cls.spec
        )

    def test_top_level_fields_are_exactly_the_declared_ones(self) -> None:
        self.assertEqual(
            set(self.result), set(CONTRACT["output"]["top_level_fields"])
        )

    def test_command_fields_are_exactly_the_declared_ones(self) -> None:
        self.assertEqual(
            set(self.result["commands"][0]), set(CONTRACT["output"]["command_fields"])
        )

    def test_contract_version_matches(self) -> None:
        self.assertEqual(self.result["contract_version"], CONTRACT["version"])

    def test_status_is_in_the_contract_enum(self) -> None:
        self.assertIn(self.result["status"], CONTRACT["output"]["status"])

    def test_skills_match_the_spec(self) -> None:
        self.assertEqual(set(CONTRACT["skills"]), set(self.spec.skills))

    def test_every_skill_parameter_has_an_output_field(self) -> None:
        declared = set(CONTRACT["output"]["command_fields"])
        for name, skill in CONTRACT["skills"].items():
            for parameter in skill["params"]:
                self.assertIn(parameter, declared, f"{name}.{parameter}")


class HumanTestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = spec_module.load()
        cls.rows = [
            json.loads(line)
            for line in (ROOT / "data" / "human" / "test.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_every_row_is_schema_valid(self) -> None:
        broken = []
        for row in self.rows:
            commands = tuple(
                realize_module.Command(**{key: value for key, value in command.items() if key in realize_module.Command.__dataclass_fields__})
                for command in row["structure"]["commands"]
            )
            structure = realize_module.Structure(
                row["intent"], row["structure"]["n_cmds"], row["structure"]["relation"], commands
            )
            errors = oracle.schema_errors(self.spec, structure, row["intent"], row.get("prev"))
            if errors:
                broken.append((row["text"], errors))
        self.assertEqual(broken[:3], [])

    def test_status_matches_the_intent(self) -> None:
        for row in self.rows:
            if row["intent"] == "REJECTED":
                self.assertEqual(row["status"], "rejected", row["text"])
            elif row["intent"] == "OUT_OF_SCOPE":
                self.assertEqual(row["status"], "out_of_scope", row["text"])
            elif row["intent"] == "UNDERSPECIFIED" or (
                row["structure"]["commands"]
                and any(
                    command["place"] == oracle.UNKNOWN_PLACE
                    for command in row["structure"]["commands"]
                )
            ):
                self.assertEqual(row["status"], "review", row["text"])
            else:
                self.assertEqual(row["status"], "accepted", row["text"])


if __name__ == "__main__":
    unittest.main()
