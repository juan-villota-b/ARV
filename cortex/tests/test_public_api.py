"""La API pública que consume ARV.

Estas pruebas usan la corrida congelada y el sitio de ejemplo. No tocan el
entrenamiento ni el corpus: verifican el contrato que ve el robot.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from cortex_model import Cortex  # noqa: E402


class PublicApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.cortex = Cortex()

    @classmethod
    def tearDownClass(cls) -> None:
        # Vuelve al sitio del repositorio por si otra prueba lo cambió.
        from model import site as site_module

        site_module.configure()

    def test_contract_shape_is_stable(self) -> None:
        result = self.cortex.parse("ve a la cocina despacio")
        self.assertEqual(result["contract_version"], "1.1.0")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["n_cmds"], 1)
        self.assertEqual(result["relation"], None)
        self.assertNotIn("_latency_ms", result)
        command = result["commands"][0]
        self.assertEqual(command["skill"], "GOTO")
        self.assertEqual(command["place"], "cocina")
        self.assertEqual(command["mods"], ["slow"])

    def test_sequence_keeps_both_commands(self) -> None:
        result = self.cortex.parse("anda a la cocina y después vuelve rápido")
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["n_cmds"], 2)
        self.assertEqual(result["relation"], "sequence")
        skills = [command["skill"] for command in result["commands"]]
        self.assertEqual(skills, ["GOTO", "RETURN_HOME"])

    def test_out_of_scope_does_not_move(self) -> None:
        result = self.cortex.parse("abre la puerta")
        self.assertIn(result["status"], {"rejected", "out_of_scope", "review"})
        self.assertEqual(result["commands"], [])

    def test_a_renamed_place_comes_from_the_site(self) -> None:
        site = {
            "places": [
                {"id": "cocina_principal", "aliases": ["cocina", "la cocina"]},
                {"id": "sala", "aliases": ["sala", "la sala"]},
            ]
        }
        from model import site as site_module

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "site.json"
            path.write_text(json.dumps(site), encoding="utf-8")
            try:
                cortex = Cortex(site_path=path)
                result = cortex.parse("ve a la cocina")
            finally:
                site_module.configure()
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(result["commands"][0]["place"], "cocina_principal")

    def test_latency_is_opt_in(self) -> None:
        result = self.cortex.parse("gira 90 grados", with_latency=True)
        self.assertIn("_latency_ms", result)
        self.assertGreaterEqual(result["_latency_ms"], 0.0)


if __name__ == "__main__":
    unittest.main()
