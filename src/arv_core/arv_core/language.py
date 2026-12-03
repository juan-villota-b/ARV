"""STOP keyword preemption (PLAN.md section 6.3).

STOP must never wait for the language model. It is recognized on the raw text
before CORTEX is called.

Safety note: the bare Spanish word "para" is also a preposition ("ve para la
sala"). It stops the robot only when it is the whole message; inside a longer
phrase it is not a stop word. Accented "pará" and "parate"/"detente"/"alto"
are unambiguous imperatives.
"""

from __future__ import annotations

import re
import unicodedata

STOP_PHRASES = {
    "para",
    "parate",
    "pará",
    "paráte",
    "detente",
    "detenete",
    "alto",
    "stop",
    "frena",
    "frenate",
    "quieto",
    "quedate quieto",
    "no te muevas",
    "stop now",
    "halt",
}

_STOP_PREFIX = re.compile(
    r"^(par[aá](?:te|te ya| ya| ahora)?|detente|alto|stop|frena|quieto)$"
)

_FILLERS = ("por favor", "ya", "ahora", "robot", "porfa")


def normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in stripped)
    normalized = " ".join(cleaned.casefold().split())
    for filler in _FILLERS:
        normalized = re.sub(rf"\b{re.escape(filler)}\b", " ", normalized)
    return " ".join(normalized.split())


def is_stop_command(text: str) -> bool:
    normalized = normalize_text(text)
    if not normalized:
        return False
    if normalized in STOP_PHRASES:
        return True
    # "pará ya", "detente ahora": the filler removal above collapses these.
    return bool(_STOP_PREFIX.match(normalized))


_UNSUPPORTED = re.compile(
    r"\b(abre|abri|abrir|cierra|cerra|cerrar|agarra|agarrar|toma|tomar|levanta|levantar|"
    r"subi|subir|habla|hablar|deci|decir|enciende|encende|encender|apaga|apagar|empuja|empujar|"
    r"jala|jalar|sirve|servir)\b"
)


def unsupported_action(text: str) -> str | None:
    """Return the unsupported verb when the order needs a non-existent affordance.

    CORTEX is a language model: occasionally it maps "abrí la puerta" to a valid
    skill. ARV owns the physical affordances, so the robot rejects manipulation
    verbs deterministically before any motion.
    """
    normalized = normalize_text(text)
    match = _UNSUPPORTED.search(normalized)
    if match is None:
        return None
    return match.group(1)


_NUMBER_WORDS = {
    "un": 1, "una": 1, "uno": 1,
    "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
}
_SPIN = re.compile(r"\b(\d+|un|una|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)\s+(?:vueltas?|giros?)\b")
_REPEAT = re.compile(r"\b(\d+|un|una|dos|tres|cuatro|cinco)\s+veces\b")


def parse_spin(text: str) -> int | None:
    """"date cinco vueltas" -> 5. ARV extension; CORTEX has no SPIN skill."""
    match = _SPIN.search(normalize_text(text))
    if match is None:
        return None
    token = match.group(1)
    value = int(token) if token.isdigit() else _NUMBER_WORDS.get(token)
    if value is None or not (1 <= value <= 20):
        return None
    return value


def parse_repetitions(text: str) -> int | None:
    match = _REPEAT.search(normalize_text(text))
    if match is None:
        return None
    token = match.group(1)
    value = int(token) if token.isdigit() else _NUMBER_WORDS.get(token)
    if value is None or not (1 <= value <= 5):
        return None
    return value


def wants_move_until(text: str) -> bool:
    normalized = normalize_text(text)
    if "avanz" not in normalized and "adelante" not in normalized:
        return False
    if "hasta" not in normalized:
        return False
    return any(
        word in normalized
        for word in ("veas", "ver", "encuentres", "encuentre", "haya", "choques", "toques")
    )
