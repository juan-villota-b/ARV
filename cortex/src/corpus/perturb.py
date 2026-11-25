"""Perturbación de superficie: cómo llega escrito el habla de un usuario real.

El corpus limpio es texto gramatical. Un usuario real escribe con prisa: se
equivoca de tecla, corta palabras, deja una palabra a medias y la repite, mete
muletillas y duplica sin querer. Este módulo simula esa capa y solo esa capa:
**no toca la estructura declarada**. El generador sigue declarando la misma
intención, el mismo lugar y las mismas cantidades; lo que cambia es la
superficie que el modelo lee (S3: ruido, palabras cortadas, mala ortografía).

| Familia | Qué modela | Ejemplo |
|---|---|---|
| `typo` | tecleo o confusión de oído, y palabra cortada | `cocina` → `coci`, `vamos` → `bamos` |
| `elide` | caída de palabra de función y apócope | `andá a la cocina` → `andá cocina` |
| `repair` | falso arranque con autocorrección | `andá a la co no cocina` |
| `disfluency` | muletillas en frontera de palabra | `eh andá a la cocina` |
| `repeat` | repetición de una palabra o un grupo corto | `dos dos metros` |

Las tasas de ``LEVELS`` se calibraron contra el CER realizado sobre una muestra
de frases de 6 a 12 palabras; los tests fijan las bandas y no se reajustan
mirando el test. ``typo``, ``elide`` y ``disfluency`` se aplican por token
elegible; ``repair`` y ``repeat`` se aplican por frase, porque son fenómenos de
frase y no de palabra.

Determinismo: la semilla se deriva de ``(seed, level, text)``, nunca del RNG
global. La misma frase con la misma semilla produce siempre la misma salida, y
``describe()`` reporta el CER y el WER realizados para que el número quede
registrado junto a la medición, igual que ``noise.describe``.

Lo que este módulo NO hace: cambiar el orden de la información ni borrar el
verbo que lleva la acción. Una frase degradada sigue diciendo lo mismo, peor
escrita.
"""

from __future__ import annotations

import random

from noise import cer, wer
from text import normalize

FAMILIES = ("typo", "elide", "repair", "disfluency", "repeat")

LEVELS = {
    "light": {"typo": 0.04, "elide": 0.06, "repair": 0.03, "disfluency": 0.05, "repeat": 0.03},
    "moderate": {"typo": 0.08, "elide": 0.12, "repair": 0.06, "disfluency": 0.10, "repeat": 0.06},
    "harsh": {"typo": 0.16, "elide": 0.22, "repair": 0.12, "disfluency": 0.18, "repeat": 0.12},
}

DEFAULT_LEVEL = "moderate"

# Solo se eliden palabras de función: el verbo que lleva la acción nunca está
# en esta lista, y por eso la información de la frase sobrevive. `no` tampoco
# está: borrar la negación invierte el significado.
FUNCTION_WORDS = frozenset(
    {
        "el", "la", "los", "las", "un", "una", "unos", "unas",
        "de", "del", "al", "a", "en", "por", "con", "para", "que",
    }
)

FILLERS = ("eh", "bueno", "digamos", "este", "osea")

# Confusiones que el oído y el teclado no distinguen en español. `ll`/`qu` se
# manejan como pares porque la sustitución es de dos caracteres.
_CONFUSIONS: dict[str, tuple[str, ...]] = {
    "b": ("v",),
    "v": ("b",),
    "s": ("z", "c"),
    "z": ("s", "c"),
    "c": ("s", "z"),
    "j": ("g",),
    "g": ("j",),
}

# Una entrada sin tokens no tiene superficie que degradar. El contrato del
# módulo es no devolver nunca vacío, así que se emite una muletilla: marca la
# fila como habla y evita que el pipeline reciba una secuencia de longitud cero.
EMPTY_FALLBACK = "eh"


def _confusable_variants(word: str) -> list[str]:
    """Sustituciones plausibles de una palabra ya normalizada."""
    variants: list[str] = []
    for index, char in enumerate(word):
        for replacement in _CONFUSIONS.get(char, ()):
            variants.append(word[:index] + replacement + word[index + 1 :])
        if char == "c" and index + 1 < len(word) and word[index + 1] in "ei":
            variants.append(word[:index] + "s" + word[index + 1 :])
        if char == "g" and index + 1 < len(word) and word[index + 1] in "ei":
            variants.append(word[:index] + "j" + word[index + 1 :])
    for index in range(len(word) - 1):
        pair = word[index : index + 2]
        if pair == "ll":
            variants.append(word[:index] + "y" + word[index + 2 :])
        elif pair == "qu":
            variants.append(word[:index] + "k" + word[index + 2 :])
    if word.startswith("y"):
        variants.append("ll" + word[1:])
    if word[0] in "aeiou":
        variants.append("h" + word)
    elif word[0] == "h" and len(word) > 1:
        variants.append(word[1:])
    return variants


def _swap_letters(word: str, rng: random.Random) -> str:
    """Intercambia dos letras contiguas."""
    index = rng.randrange(1, max(2, len(word) - 1))
    return word[:index] + word[index + 1] + word[index] + word[index + 2 :]


def _drop_letter(word: str, rng: random.Random) -> str:
    index = rng.randrange(1, len(word))
    return word[:index] + word[index + 1 :]


def _double_letter(word: str, rng: random.Random) -> str:
    index = rng.randrange(0, len(word))
    return word[: index + 1] + word[index:]


def _cut_word(word: str, rng: random.Random) -> str:
    """Corta la palabra a 2-4 letras, como un audio que se pierde a mitad."""
    if len(word) < 5:
        return word
    return word[: rng.randint(2, min(4, len(word) - 1))]


def _corrupt_typos(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Error de una letra, confusión ortográfica o palabra cortada."""
    out: list[str] = []
    for token in tokens:
        if not token.isalpha() or len(token) < 3 or rng.random() >= rate:
            out.append(token)
            continue
        variants = _confusable_variants(token)
        roll = rng.random()
        if variants and roll < 0.45:
            out.append(rng.choice(variants))
        elif roll < 0.65:
            out.append(_drop_letter(token, rng))
        elif roll < 0.75:
            out.append(_double_letter(token, rng))
        elif roll < 0.85:
            out.append(_swap_letters(token, rng))
        elif len(token) >= 5:
            out.append(_cut_word(token, rng))
        else:
            out.append(_drop_letter(token, rng))
    return out


def _elide_tokens(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Cae una palabra de función y, a veces, la `s` final de un verbo."""
    out: list[str] = []
    for token in tokens:
        if token in FUNCTION_WORDS and len(tokens) > 1 and rng.random() < rate:
            continue
        out.append(token)
    if not out:
        out = tokens[:1]
    for index, token in enumerate(out):
        if (
            len(token) >= 5
            and token.endswith("s")
            and token not in FUNCTION_WORDS
            and rng.random() < rate / 2
        ):
            out[index] = token[:-1]
    return out


def _repair_tokens(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Falso arranque: se corta una palabra, se dice «no» y se repite entera."""
    if rng.random() >= rate:
        return tokens
    candidates = [
        index
        for index, token in enumerate(tokens)
        if len(token) >= 4 and token.isalpha() and token not in FUNCTION_WORDS
    ]
    if not candidates:
        return tokens
    index = rng.choice(candidates)
    word = tokens[index]
    cut = rng.randint(2, max(2, len(word) - 2))
    return [*tokens[:index], word[:cut], "no", word, *tokens[index + 1 :]]


def _add_fillers(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Muletillas en frontera de token, nunca dos a menos de tres tokens."""
    out: list[str] = []
    last = -3
    for index, token in enumerate(tokens):
        if index - last >= 3 and rng.random() < rate:
            out.append(rng.choice(FILLERS))
            last = index
        out.append(token)
    return out


def _repeat_tokens(tokens: list[str], rng: random.Random, rate: float) -> list[str]:
    """Repite una palabra o un grupo de dos, como quien retoma una idea."""
    if rng.random() >= rate:
        return tokens
    candidates = [
        index for index, token in enumerate(tokens) if token not in FUNCTION_WORDS and len(token) >= 2
    ]
    index = rng.choice(candidates) if candidates else rng.randrange(len(tokens))
    size = 1 if rng.random() < 0.7 else 2
    size = min(size, len(tokens) - index)
    return [*tokens[:index], *tokens[index : index + size], *tokens[index:]]


_APPLY = {
    "typo": _corrupt_typos,
    "elide": _elide_tokens,
    "repair": _repair_tokens,
    "disfluency": _add_fillers,
    "repeat": _repeat_tokens,
}


def _validate(level: str, families: tuple[str, ...]) -> None:
    if level not in LEVELS:
        raise ValueError(f"nivel desconocido: {level}")
    for family in families:
        if family not in FAMILIES:
            raise ValueError(f"familia desconocida: {family}")


def degrade(
    text: str,
    seed: int,
    level: str = "moderate",
    families: tuple[str, ...] | None = None,
) -> str:
    """Devuelve la versión degradada de ``text`` con las familias pedidas.

    ``families`` se aplica en el orden recibido. Con ``None`` se aplican todas
    en el orden de ``FAMILIES``; con ``()`` no se aplica ninguna y la salida es
    el texto normalizado.
    """
    selected = FAMILIES if families is None else tuple(families)
    _validate(level, selected)
    tokens = normalize(text).split()
    if not tokens:
        return EMPTY_FALLBACK
    rng = random.Random(f"{seed}:{level}:{text}")
    rates = LEVELS[level]
    for family in selected:
        tokens = _APPLY[family](tokens, rng, rates[family])
    out = " ".join(tokens)
    return out or " ".join(normalize(text).split()) or EMPTY_FALLBACK


def degrade_many(texts: list[str], seed: int, level: str = "moderate") -> list[str]:
    """Degrada cada frase con la misma semilla; el texto entra en la semilla."""
    return [degrade(text, seed, level) for text in texts]


def _mean_word_delta(references: list[str], hypotheses: list[str]) -> float:
    """Diferencia media de palabras entre la salida y la referencia."""
    if not references:
        return 0.0
    total = sum(
        len(normalize(hyp).split()) - len(normalize(ref).split())
        for ref, hyp in zip(references, hypotheses, strict=False)
    )
    return total / len(references)


def describe(texts: list[str], seed: int, level: str = "moderate") -> dict:
    """CER, WER y delta de palabras realizados, por familia y combinado.

    ``level`` es opcional: sin él se reporta ``moderate``, y con él se puede
    registrar la banda que se midió. ``word_delta`` es la media de palabras
    agregadas (positivo) o perdidas (negativo) por frase.
    """
    _validate(level, ())
    result: dict[str, dict] = {}
    deltas: dict[str, float] = {}
    for family in FAMILIES:
        generated = [degrade(text, seed, level, (family,)) for text in texts]
        result[family] = {
            "cer": round(cer(texts, generated), 4),
            "wer": round(wer(texts, generated), 4),
        }
        deltas[family] = round(_mean_word_delta(texts, generated), 4)
    combined = degrade_many(texts, seed, level)
    result["all"] = {
        "cer": round(cer(texts, combined), 4),
        "wer": round(wer(texts, combined), 4),
    }
    deltas["all"] = round(_mean_word_delta(texts, combined), 4)
    result["word_delta"] = deltas
    return result
