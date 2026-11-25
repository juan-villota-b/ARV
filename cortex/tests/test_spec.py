"""Contrato de la especificación de estructuras.

Estas pruebas fijan lo que el generador va a dar por sentado: que el catálogo
existe, que las clases del léxico resuelven, que las cantidades llevan su valor
y que la validación detecta las inconsistencias en vez de tragárselas.
"""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import spec as spec_module  # noqa: E402


class SpecLoadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = spec_module.load()

    def test_the_real_spec_is_valid(self) -> None:
        self.assertEqual(spec_module.validate(self.spec), [])

    def test_all_thirteen_skills_exist(self) -> None:
        expected = {
            "MOVE_DISTANCE",
            "ROTATE",
            "GOTO",
            "APPROACH",
            "RETREAT",
            "MOVE_UNTIL",
            "TURN_UNTIL",
            "PATROL",
            "RETURN_HOME",
            "PAUSE",
            "RESUME",
            "STOP",
            "STATUS",
        }
        self.assertEqual(set(self.spec.skills), expected)

    def test_every_skill_group_is_declared(self) -> None:
        for skill in self.spec.skills.values():
            self.assertIn(skill.group, self.spec.groups)

    def test_places_have_forms_with_article(self) -> None:
        for place in self.spec.places:
            self.assertTrue(place.forms)
            for form in place.forms:
                self.assertTrue(
                    form.startswith(("el ", "la ")) or " " not in form,
                    f"{place.name}: '{form}' debería llevar artículo",
                )

    def test_quantities_carry_their_value(self) -> None:
        for key in ("QTY_DIST", "QTY_ANGLE", "QTY_REP"):
            for item in self.spec.quantities[key]:
                self.assertIn("value", item, f"{key}/{item['text']} sin valor")
        for item in self.spec.quantities["DEGREE"]:
            self.assertIn("bucket", item, f"DEGREE/{item['text']} sin cubeta")

    def test_degree_buckets_are_the_contract_ones(self) -> None:
        allowed = {"barely", "little", "half", "plenty", "all"}
        buckets = {item["bucket"] for item in self.spec.quantities["DEGREE"]}
        self.assertEqual(buckets, allowed)

    def test_class_forms_fall_back_to_neutral(self) -> None:
        forms = self.spec.class_forms("VERB_MOVE", "registro_inexistente")
        self.assertEqual(forms, self.spec.classes["VERB_MOVE"]["neutral"])

    def test_space_is_large_enough_to_need_a_model(self) -> None:
        # La cifra que se publica es la del enumerador, no una estimación por
        # producto de patrones: son más de 2 000 estructuras distintas.
        size = spec_module.space_size(self.spec)
        self.assertGreater(size["total"], 2_000)
        self.assertEqual(
            size["total"],
            sum(size["per_skill"].values()),
            "el total tiene que ser la suma por habilidad",
        )

    def test_space_count_matches_the_enumerator(self) -> None:
        from corpus import realize as realize_module

        for max_mods in (0, 2, 6):
            expected = len(
                realize_module.enumerate_structures(self.spec, max_mods=max_mods)
            )
            self.assertEqual(
                spec_module.space_size(self.spec, max_mods=max_mods)["total"],
                expected,
            )

    def test_every_skill_has_at_least_one_pattern(self) -> None:
        for skill in self.spec.skills.values():
            self.assertTrue(skill.patterns, skill.name)


class SpecValidationTests(unittest.TestCase):
    """La validación tiene que fallar fuerte cuando la especificación se rompe."""

    def setUp(self) -> None:
        self.spec = spec_module.load()

    def _broken(self, mutate) -> list[str]:
        broken = copy.deepcopy(self.spec)
        mutate(broken)
        return spec_module.validate(broken)

    def test_catches_a_pattern_with_an_unknown_class(self) -> None:
        def mutate(spec) -> None:
            skill = spec.skills["GOTO"]
            spec.skills["GOTO"] = spec_module.Skill(
                **{**skill.__dict__, "patterns": (("VERB_MOVE", "CLASE_FANTASMA"),)}
            )

        self.assertTrue(any("CLASE_FANTASMA" in e for e in self._broken(mutate)))

    def test_catches_a_place_pattern_in_a_skill_that_rejects_places(self) -> None:
        def mutate(spec) -> None:
            skill = spec.skills["STOP"]
            spec.skills["STOP"] = spec_module.Skill(
                **{**skill.__dict__, "patterns": (("PLACE",),)}
            )

        self.assertTrue(any("PLACE" in e for e in self._broken(mutate)))

    def test_catches_an_unknown_modifier(self) -> None:
        def mutate(spec) -> None:
            skill = spec.skills["MOVE_DISTANCE"]
            spec.skills["MOVE_DISTANCE"] = spec_module.Skill(
                **{**skill.__dict__, "mods": (*skill.mods, "turbo")}
            )

        self.assertTrue(any("turbo" in e for e in self._broken(mutate)))


if __name__ == "__main__":
    unittest.main()
