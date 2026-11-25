"""Contrato de la perturbación de superficie del corpus.

Fija lo que el generador da por sentado: que la perturbación es determinista,
que no inventa caracteres fuera del alfabeto declarado, que ninguna familia
vacía la frase y que el CER realizado cae en la banda de cada nivel. Si alguna
de esas cosas cambia, el corpus deja de representar lo que se midió.
"""

from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from corpus import perturb  # noqa: E402
from noise import cer  # noqa: E402
from text import normalize  # noqa: E402

ALPHABET = frozenset("abcdefghijklmnopqrstuvwxyz0123456789ñ% ")

# Cuarenta frases de 6 a 12 palabras, del dominio del robot y con registros
# distintos. Es la muestra con la que se calibró el CER; los tests de banda
# usan exactamente esta muestra para que el número sea reproducible.
SAMPLE: tuple[str, ...] = (
    "andá dos metros hacia adelante y después girá a la izquierda",
    "prende la luz de la cocina y apaga la del pasillo",
    "volvé a la base por el camino más corto que encuentres",
    "girá noventa grados a la derecha y avanzá tres metros",
    "acercate a la mesa hasta quedar a medio metro de distancia",
    "patrullá el pasillo de la oficina durante cinco minutos",
    "detente en seco porque hay un obstáculo en el camino",
    "subí la velocidad al sesenta por ciento y mantenela",
    "bajá la escalera despacio y esperá a que te siga",
    "buscá la puerta principal y esperá ahí sin moverte",
    "retrocedé medio metro para no chocar con la pared",
    "movete hasta el final del pasillo y volvé enseguida",
    "encendé el motor y apagalo cuando llegues al taller",
    "girá hasta quedar mirando hacia la ventana del salón",
    "avanzá recto hasta encontrar la marca azul del piso",
    "pausá la tarea actual y reanudala en un minuto",
    "llevá el paquete hasta la oficina del segundo piso",
    "esperá tres segundos antes de seguir con el recorrido",
    "seguí la línea negra hasta la salida de emergencia",
    "girá la cabeza a la izquierda y después a la derecha",
    "andá despacio por el pasillo porque hay gente caminando",
    "volvé al punto de partida sin tocar ninguna pared",
    "acercate al estante y tomá la caja roja pequeña",
    "detente justo antes de la puerta y esperá instrucciones",
    "patrullá toda la planta baja durante diez minutos seguidos",
    "subí por la rampa y girá a la derecha en la esquina",
    "apagá todas las luces antes de salir del edificio",
    "movete dos metros a la izquierda y quedate quieto",
    "encendé la cámara y mostrame lo que hay adelante",
    "buscá el cargador y llevalo hasta la mesa grande",
    "girá cuarenta y cinco grados y avanzá hasta el mueble",
    "esperá a que termine el turno y después volvé a casa",
    "retrocedé despacio hasta salir del cuarto pequeño",
    "seguí al usuario a una distancia segura de un metro",
    "pausá el recorrido y avisame si hay algo raro",
    "llevá la bandeja a la mesa del fondo sin derramarla",
    "subí la temperatura del horno a doscientos grados",
    "andá a la cocina y traeme un vaso de agua fría",
    "girá sobre tu eje y contá cuántas cajas hay acá",
    "volvé a la estación de carga y quedate esperando",
)

PHRASE = "andá a la cocina y traeme un vaso de agua fría"

LONG_PHRASE = (
    "andá a la cocina y traeme un vaso de agua fría y después volvé "
    "a la base por el camino corto"
)


def clean(text: str) -> str:
    """Texto normalizado con espacios simples."""
    return " ".join(normalize(text).split())


class AlphabetTests(unittest.TestCase):
    def test_output_uses_only_the_declared_alphabet(self) -> None:
        for level in perturb.LEVELS:
            for seed in range(8):
                for text in ("andá al 60 % del recorrido", "subí 3 metros", *SAMPLE[:4]):
                    out = perturb.degrade(text, seed, level)
                    self.assertLessEqual(set(out), ALPHABET, (level, seed, text, out))

    def test_blank_input_does_not_produce_empty_text(self) -> None:
        for level in perturb.LEVELS:
            for text in ("", "   ", "\n\t"):
                self.assertTrue(perturb.degrade(text, 0, level).strip(), (level, text))


class DeterminismTests(unittest.TestCase):
    def test_same_seed_same_level_same_output(self) -> None:
        for family in perturb.FAMILIES:
            first = perturb.degrade(PHRASE, 17, "moderate", (family,))
            second = perturb.degrade(PHRASE, 17, "moderate", (family,))
            self.assertEqual(first, second, family)
        self.assertEqual(
            perturb.degrade(PHRASE, 17, "moderate"),
            perturb.degrade(PHRASE, 17, "moderate"),
        )

    def test_different_seeds_change_at_least_one_family(self) -> None:
        distinct = {
            family: {perturb.degrade(LONG_PHRASE, seed, "harsh", (family,)) for seed in range(10)}
            for family in perturb.FAMILIES
        }
        self.assertTrue(
            any(len(outputs) > 1 for outputs in distinct.values()),
            {family: len(outputs) for family, outputs in distinct.items()},
        )

    def test_degrading_without_families_returns_the_normalized_text(self) -> None:
        self.assertEqual(perturb.degrade(PHRASE, 5, "harsh", ()), clean(PHRASE))


class FamilyTests(unittest.TestCase):
    def test_every_family_changes_a_ten_word_phrase(self) -> None:
        expected = clean(PHRASE)
        for family in perturb.FAMILIES:
            changed = [
                out
                for seed in range(100)
                if (out := perturb.degrade(PHRASE, seed, "harsh", (family,))) != expected
            ]
            self.assertTrue(changed, family)

    def test_typo_invents_a_token_outside_the_original_vocabulary(self) -> None:
        original = set(clean(PHRASE).split())
        found = False
        for seed in range(40):
            out = set(perturb.degrade(PHRASE, seed, "harsh", ("typo",)).split())
            if out - original:
                found = True
                break
        self.assertTrue(found)

    def test_typo_cuts_a_word_short(self) -> None:
        # «cocina» se corta a 2-4 letras; el corte tiene que aparecer alguna vez.
        found = False
        for seed in range(40):
            tokens = perturb.degrade("andá a la cocina", seed, "harsh", ("typo",)).split()
            if any(token != "cocina" and "cocina".startswith(token) and 2 <= len(token) <= 4 for token in tokens):
                found = True
                break
        self.assertTrue(found)

    def test_repair_keeps_the_corrected_word(self) -> None:
        original = clean("andá a la cocina").split()
        hits = 0
        for seed in range(40):
            tokens = perturb.degrade("andá a la cocina", seed, "harsh", ("repair",)).split()
            if tokens == original:
                continue
            hits += 1
            index = tokens.index("no")
            self.assertGreater(index, 0, tokens)
            self.assertLess(index, len(tokens) - 1, tokens)
            prefix = tokens[index - 1]
            corrected = tokens[index + 1]
            self.assertIn(corrected, original)
            self.assertTrue(corrected.startswith(prefix))
            self.assertLess(len(prefix), len(corrected))
        self.assertGreater(hits, 0)

    def test_elide_never_drops_the_whole_phrase(self) -> None:
        for seed in range(20):
            out = perturb.degrade("de la que", seed, "harsh", ("elide",))
            self.assertTrue(out.strip(), seed)

    def test_disfluency_keeps_fillers_apart(self) -> None:
        for seed in range(20):
            tokens = perturb.degrade(LONG_PHRASE, seed, "harsh", ("disfluency",)).split()
            positions = [index for index, token in enumerate(tokens) if token in perturb.FILLERS]
            gaps = [b - a for a, b in itertools.pairwise(positions)]
            self.assertTrue(all(gap >= 3 for gap in gaps), (seed, tokens))


class BatchTests(unittest.TestCase):
    def test_degrade_many_preserves_length_order_and_individual_results(self) -> None:
        texts = ["andá a la cocina", "girá noventa grados", "volvé a la base"]
        out = perturb.degrade_many(texts, 11, "moderate")
        self.assertEqual(len(out), len(texts))
        for text, degraded in zip(texts, out, strict=True):
            self.assertEqual(degraded, perturb.degrade(text, 11, "moderate"))


class ReportTests(unittest.TestCase):
    def test_describe_reports_per_family_and_combined_metrics(self) -> None:
        report = perturb.describe(SAMPLE[:6], 3, "moderate")
        expected_families = set(perturb.FAMILIES)
        self.assertEqual(set(report), expected_families | {"all", "word_delta"})
        for family in expected_families:
            self.assertEqual(set(report[family]), {"cer", "wer"})
            self.assertGreaterEqual(report[family]["cer"], 0.0)
            self.assertGreaterEqual(report[family]["wer"], 0.0)
        self.assertEqual(set(report["all"]), {"cer", "wer"})
        self.assertEqual(set(report["word_delta"]), expected_families | {"all"})
        self.assertGreater(report["word_delta"]["disfluency"], 0.0)
        self.assertLess(report["word_delta"]["elide"], 0.0)

    def test_sample_sentences_have_six_to_twelve_words(self) -> None:
        self.assertEqual(len(SAMPLE), 40)
        for sentence in SAMPLE:
            words = clean(sentence).split()
            self.assertGreaterEqual(len(words), 6, sentence)
            self.assertLessEqual(len(words), 12, sentence)

    def test_realized_cer_stays_inside_the_declared_bands(self) -> None:
        bands = {"light": (0.01, 0.10), "moderate": (0.05, 0.20), "harsh": (0.12, 0.32)}
        realized: dict[str, float] = {}
        for level, (low, high) in bands.items():
            report = perturb.describe(SAMPLE, 2026, level)
            value = report["all"]["cer"]
            realized[level] = value
            self.assertGreaterEqual(value, low, (level, value))
            self.assertLessEqual(value, high, (level, value))
        self.assertLess(realized["light"], realized["moderate"])
        self.assertLess(realized["moderate"], realized["harsh"])

    def test_describe_cer_matches_the_generated_batch(self) -> None:
        generated = perturb.degrade_many(SAMPLE[:8], 9, "harsh")
        report = perturb.describe(SAMPLE[:8], 9, "harsh")
        self.assertAlmostEqual(report["all"]["cer"], round(cer(SAMPLE[:8], generated), 4), places=4)


if __name__ == "__main__":
    unittest.main()
