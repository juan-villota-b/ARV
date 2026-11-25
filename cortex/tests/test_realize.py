"""Contrato del generador: enumeración, realización y ausencia de colisiones.

Una colisión de etiquetas es el error más caro del corpus: dos estructuras
distintas que producen la misma frase. No se nota hasta que el modelo aprende a
adivinar. Acá se verifica sobre todo el espacio, no sobre una muestra.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import oracle  # noqa: E402
from corpus import realize as realize_module  # noqa: E402
from corpus import spec as spec_module  # noqa: E402


class EnumerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = spec_module.load()
        cls.structures = realize_module.enumerate_structures(cls.spec, max_mods=3)

    def test_the_configured_space_matches_the_published_count(self) -> None:
        import tomllib

        config = tomllib.loads(
            (ROOT / "configs" / "corpus-lite.toml").read_text(encoding="utf-8")
        )
        expected = len(
            realize_module.enumerate_structures(self.spec, max_mods=config["max_mods"])
        )
        self.assertEqual(
            spec_module.space_size(self.spec, max_mods=config["max_mods"])["total"],
            expected,
        )

    def test_every_declared_skill_is_represented(self) -> None:
        skills = {structure.commands[0].skill for structure in self.structures}
        self.assertEqual(skills, set(self.spec.skills))

    def test_every_structure_passes_the_schema(self) -> None:
        broken = []
        for structure in self.structures:
            errors = oracle.schema_errors(self.spec, structure, "COMMAND", None)
            if errors:
                broken.append((structure, errors))
        self.assertEqual(broken[:3], [])

    def test_ranges_respect_the_contract(self) -> None:
        for structure in self.structures:
            command = structure.commands[0]
            if command.distance_m is not None and command.skill == "RETREAT":
                self.assertLessEqual(command.distance_m, 1.0)
            if command.standoff_m is not None:
                self.assertLessEqual(command.standoff_m, 2.0)


class RealizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.spec = spec_module.load()
        cls.structures = realize_module.enumerate_structures(cls.spec, max_mods=3)

    def test_every_structure_realizes_in_every_register(self) -> None:
        for structure in self.structures:
            for register in self.spec.registers:
                text = realize_module.realize(self.spec, structure, register, 0)
                self.assertTrue(text.strip(), structure)

    def test_no_contraction_is_left_broken(self) -> None:
        for structure in self.structures:
            text = realize_module.realize(self.spec, structure, "neutral", 0)
            for broken in (" a el ", " de el ", "hacia a ", "para el el "):
                self.assertNotIn(broken, f" {text} ", f"{broken!r} en {text!r}")

    def test_direction_is_visible_in_the_text(self) -> None:
        for structure in self.structures:
            command = structure.commands[0]
            if command.skill != "MOVE_DISTANCE" or command.distance_m is None:
                continue
            text = " " + realize_module.realize(self.spec, structure, "neutral", 0) + " "
            if command.direction == "backward":
                forms = oracle.skill_verb_forms(self.spec, "MOVE_DISTANCE")
                back = self.spec.classes["VERB_BACK"]["neutral"]
                self.assertTrue(
                    any(f" {form} " in text for form in back),
                    f"ida atrás sin marca: {text!r}",
                )
                del forms

    def test_negative_angle_says_the_side(self) -> None:
        for structure in self.structures:
            command = structure.commands[0]
            if command.skill != "ROTATE" or command.angle_deg is None:
                continue
            if command.angle_deg >= 0:
                continue
            text = realize_module.realize(self.spec, structure, "neutral", 0)
            self.assertIn("derecha", text, text)

    def test_no_text_belongs_to_two_structures(self) -> None:
        """La misma frase no puede tener dos etiquetas distintas."""
        seen: dict[str, str] = {}
        collisions: list[tuple[str, str, str]] = []
        for structure in self.structures:
            for register in self.spec.registers:
                text = realize_module.realize(self.spec, structure, register, 0)
                key = " ".join(text.split())
                previous = seen.setdefault(key, structure.structure_id)
                if previous != structure.structure_id:
                    collisions.append((key, previous, structure.structure_id))
        self.assertEqual(collisions[:5], [])


if __name__ == "__main__":
    unittest.main()
