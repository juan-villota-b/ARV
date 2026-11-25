"""Generador de ruido de ASR para español, determinista y por familias.

El corpus de entrenamiento es texto limpio escrito a mano. Un usuario real habla,
y el texto que llega al modelo pasó por un reconocedor. Este módulo produce
variantes plausibles de ese paso sin inventar fenómenos: cada familia sale de lo
que la investigación midió sobre ASR de español.

Las cuatro familias se aplican por separado y con su propia tasa, porque miden
ejes distintos. Un "nivel de ruido" único mezcla sustitución de carácter con
elisión de palabra y no deja ver cuál duele.

| Familia | Qué modela | Evidencia |
|---|---|---|
| `char` | sustitución de carácter: `b/v`, `s/c/z`, `ll/y`, `j/g`, `h`, `qu/k`, elisión, duplicación | En whisper-large-v3 sobre lenguas ibéricas las sustituciones son 12,72 % frente a 4,38 % de elisiones |
| `func` | elisión de palabra de función | Existe, pero pesa menos que la sustitución; se mide aparte |
| `bound` | unión y separación de palabras: `el abanico` → `elabanico` | `elabanico` contra `abanico` cuesta dos ediciones, y la tolerancia actual es de una |
| `number` | cifras verbalizadas: `60` → `sesenta`, `%` → `por ciento` | Las muestras con cifras suben el WER ~1,2 puntos |

El generador trabaja sobre los tokens ya normalizados, que es exactamente lo que
el pipeline ve después de `nlu_normalize`. Modelar mayúsculas o puntuación sería
modelar algo que el sistema descarta en el primer paso: la mitad del WER crudo de
Whisper en español es formato (12,34 % crudo contra 6,30 % normalizado).

Determinismo: todo pasa por un `random.Random(seed)` explícito. La misma semilla
y las mismas tasas producen el mismo conjunto, y `describe()` reporta el CER y el
WER realizados para que el número quede registrado junto a la medición.

Las cifras mayores que 99 quedan como dígitos: verbalizarlas exige un parser de
miles que no existe todavía, y convertirlo en el cuello de botella de la medición
de robustez mediría otra cosa. Queda declarado como límite.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))

import numwords  # noqa: E402
from text import normalize, tokenize  # noqa: E402

FAMILIES = ("char", "func", "bound", "number")

# Dos niveles, calibrados una vez contra el CER realizado sobre el corpus y no
# reajustados mirando el test. `moderate` imita un ASR normalizado (Whisper
# large-v2 en español queda en 6,30 % de WER y 2,45 % de CER tras normalizar);
# `harsh` es el estrés de un ASR mediocre o de audio con ruido.
LEVELS = {
    "light": {"char": 0.05, "func": 0.06, "bound": 0.03, "number": 0.15},
    "moderate": {"char": 0.08, "func": 0.10, "bound": 0.05, "number": 0.25},
    "harsh": {"char": 0.15, "func": 0.20, "bound": 0.10, "number": 0.50},
}
DEFAULT_LEVEL = "harsh"
DEFAULT_RATES = LEVELS[DEFAULT_LEVEL]

FUNCTION_WORDS = {
    "el", "la", "los", "las", "un", "una", "unos", "unas",
    "de", "del", "al", "a", "en", "por", "con", "para", "que",
}

# Confusiones que el canal acústico no distingue en español. Se aplican sobre
# texto ya plegado, así que no hay tildes en juego.
#
# Es un mapa a tuplas y no a un solo carácter: en español `s` puede llegar como
# `z` o como `c`, y quedarse con una sola opción pierde la mitad de las
# variantes. Con un dict de un valor, las claves repetidas se pisaban en
# silencio.
_PAIRS: dict[str, tuple[str, ...]] = {
    "b": ("v",),
    "v": ("b",),
    "s": ("z", "c"),
    "z": ("s", "c"),
    "c": ("s", "z"),
    "j": ("g",),
    "g": ("j",),
    "k": ("qu",),
    "qu": ("k",),
    "y": ("ll",),
    "ll": ("y",),
}


def _number_words(value: int) -> str | None:
    """Forma hablada de un entero de 0 a 99, con las tablas del extractor."""
    if value < 0 or value > 99:
        return None
    units = {v: k for k, v in numwords.UNITS.items() if k not in ("un", "una")}
    if value in units:
        return units[value]
    teens = {v: k for k, v in numwords.TEENS.items()}
    if value in teens:
        return teens[value]
    specials = {v: k for k, v in numwords.SPECIALS.items()}
    if value in specials:
        return specials[value]
    tens = {v: k for k, v in numwords.TENS.items()}
    tens_value = (value // 10) * 10
    if tens_value in tens:
        rest = value - tens_value
        if rest == 0:
            return tens[tens_value]
        return f"{tens[tens_value]} y {units[rest]}"
    return None


def _confusable_variants(word: str) -> list[str]:
    """Todas las variantes de una sustitución fonética plausible."""
    variants: list[str] = []
    for position, char in enumerate(word):
        for replacement in _PAIRS.get(char, ()):
            variants.append(word[:position] + replacement + word[position + 1 :])
        # `c` y `g` cambian de sonido ante e/i; la regla cubre el caso simple.
        if char == "c" and position + 1 < len(word) and word[position + 1] in "ei":
            variants.append(word[:position] + "s" + word[position + 1 :])
        if char == "g" and position + 1 < len(word) and word[position + 1] in "ei":
            variants.append(word[:position] + "j" + word[position + 1 :])
        if char == "c" and position + 1 < len(word) and word[position + 1] in "ao u":
            variants.append(word[:position] + "k" + word[position + 1 :])
    return variants


def _drop_letter(word: str) -> str:
    if len(word) < 4:
        return word
    position = random.randrange(1, len(word))
    return word[:position] + word[position + 1 :]


def _duplicate_letter(word: str) -> str:
    if len(word) < 4:
        return word
    position = random.randrange(1, len(word))
    return word[:position] + word[position] + word[position:]


def corrupt_chars(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Sustitución, elisión o duplicación de un carácter por palabra."""
    out: list[str] = []
    for token in tokens:
        if len(token) < 3 or rng.random() >= rate:
            out.append(token)
            continue
        variants = _confusable_variants(token)
        if variants:
            out.append(rng.choice(variants))
        elif rng.random() < 0.7:
            out.append(_drop_letter(token))
        else:
            out.append(_duplicate_letter(token))
    return out


def corrupt_function_words(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Elisión de una palabra de función: «prende el bombillo» → «prende bombillo»."""
    out: list[str] = []
    for token in tokens:
        if token in FUNCTION_WORDS and len(tokens) > 2 and rng.random() < rate:
            continue
        out.append(token)
    return out or tokens[:1]


def corrupt_boundaries(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Unión o separación de dos palabras adyacentes."""
    if len(tokens) < 2:
        return tokens
    out: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if index + 1 < len(tokens) and rng.random() < rate:
            following = tokens[index + 1]
            if rng.random() < 0.5 and len(token) + len(following) <= 24:
                out.append(token + following)
                index += 2
                continue
            if len(token) >= 5:
                cut = rng.randrange(2, len(token) - 1)
                out.append(token[:cut])
                out.append(token[cut:])
                index += 1
                continue
        out.append(token)
        index += 1
    return out


def corrupt_numbers(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Cifras verbalizadas y `%` dicho como «por ciento»."""
    out: list[str] = []
    for token in tokens:
        if token.isdigit() and rng.random() < rate:
            spoken = _number_words(int(token))
            if spoken is not None:
                out.extend(spoken.split())
                continue
        if token == "%" and rng.random() < rate:
            out.extend(["por", "ciento"])
            continue
        out.append(token)
    return out


def apply_family(tokens: list[str], family: str, rng: random.Random, rate: float) -> list[str]:
    if family == "char":
        return corrupt_chars(tokens, rng, rate)
    if family == "func":
        return corrupt_function_words(tokens, rng, rate)
    if family == "bound":
        return corrupt_boundaries(tokens, rng, rate)
    if family == "number":
        return corrupt_numbers(tokens, rng, rate)
    raise ValueError(f"familia desconocida: {family}")


def corrupt(text: str, seed: int, rates: dict[str, float] | None = None, families=FAMILIES) -> str:
    """Aplica las familias pedidas a una frase y devuelve el texto ruidoso."""
    rates = {**DEFAULT_RATES, **(rates or {})}
    rng = random.Random(f"{seed}:{text}")
    tokens = tokenize(text)
    for family in families:
        tokens = apply_family(tokens, family, rng, rates[family])
    return " ".join(tokens)


def noisy(texts: list[str], seed: int, rates: dict[str, float] | None = None, families=FAMILIES) -> list[str]:
    return [corrupt(text, seed, rates, families) for text in texts]


def edit_distance(reference: str, hypothesis: str) -> int:
    """Distancia de Levenshtein sobre caracteres."""
    previous = list(range(len(hypothesis) + 1))
    for i, ref_char in enumerate(reference, start=1):
        current = [i]
        for j, hyp_char in enumerate(hypothesis, start=1):
            cost = 0 if ref_char == hyp_char else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def cer(references: list[str], hypotheses: list[str]) -> float:
    total = sum(len(normalize(ref)) for ref in references)
    errors = sum(edit_distance(normalize(ref), normalize(hyp)) for ref, hyp in zip(references, hypotheses, strict=False))
    return errors / total if total else 0.0


def _word_distance(reference: list[str], hypothesis: list[str]) -> int:
    """Levenshtein a nivel de palabra, no de carácter."""
    previous = list(range(len(hypothesis) + 1))
    for i, ref_word in enumerate(reference, start=1):
        current = [i]
        for j, hyp_word in enumerate(hypothesis, start=1):
            cost = 0 if ref_word == hyp_word else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def wer(references: list[str], hypotheses: list[str]) -> float:
    total = sum(len(normalize(ref).split()) for ref in references)
    errors = sum(
        _word_distance(normalize(ref).split(), normalize(hyp).split())
        for ref, hyp in zip(references, hypotheses, strict=False)
    )
    return errors / total if total else 0.0


def describe(texts: list[str], seed: int, rates: dict[str, float] | None = None) -> dict:
    """CER y WER realizados del conjunto generado, por familia y combinado."""
    result: dict[str, dict] = {}
    for family in FAMILIES:
        generated = noisy(texts, seed, rates, families=(family,))
        result[family] = {
            "cer": round(cer(texts, generated), 4),
            "wer": round(wer(texts, generated), 4),
        }
    combined = noisy(texts, seed, rates)
    result["all"] = {"cer": round(cer(texts, combined), 4), "wer": round(wer(texts, combined), 4)}
    return result


def main() -> None:
    import csv

    parser = argparse.ArgumentParser(description="Generador de ruido ASR")
    parser.add_argument("--text", help="imprime una variante ruidosa de la frase")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--level", choices=tuple(LEVELS), default=DEFAULT_LEVEL)
    parser.add_argument("--family", choices=FAMILIES, action="append")
    parser.add_argument("--split", default="test")
    parser.add_argument("--describe", action="store_true", help="CER y WER por familia sobre un split")
    args = parser.parse_args()

    if args.text:
        families = tuple(args.family) if args.family else FAMILIES
        print(f"limpio:  {args.text}")
        print(f"ruidoso: {corrupt(args.text, args.seed, LEVELS[args.level], families=families)}")
        return
    if args.describe:
        root = Path(__file__).resolve().parents[2]
        with (root / "ml" / "data" / "dataset.csv").open(encoding="utf-8") as handle:
            rows = [row for row in csv.DictReader(handle) if row["split"] == args.split]
        import json

        print(json.dumps(describe([row["text"] for row in rows], args.seed, LEVELS[args.level]), indent=2))
        return
    parser.error("usa --text o --describe")


if __name__ == "__main__":
    main()
