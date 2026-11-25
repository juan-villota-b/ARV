"""Palabras numéricas del español, aisladas del dominio.

Este módulo es la única dependencia que el modelo de ruido tiene de las
tablas léxicas: necesita el inverso (``5 -> "cinco"``) para simular errores de
ASR sobre números dictados. El extractor de parámetros lo usará en la otra
dirección (``"cinco" -> 5``), pero esa lógica vive en el corpus, no acá.

Las tablas están normalizadas sin tildes porque entran después de ``normalize``.
"""

from __future__ import annotations

UNITS: dict[str, int] = {
    "cero": 0,
    "un": 1,
    "uno": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
    "siete": 7,
    "ocho": 8,
    "nueve": 9,
}

TEENS: dict[str, int] = {
    "diez": 10,
    "once": 11,
    "doce": 12,
    "trece": 13,
    "catorce": 14,
    "quince": 15,
    "dieciseis": 16,
    "diecisiete": 17,
    "dieciocho": 18,
    "diecinueve": 19,
}

SPECIALS: dict[str, int] = {
    "veinte": 20,
    "veintiuno": 21,
    "veintiun": 21,
    "veintiuna": 21,
    "veintidos": 22,
    "veintitres": 23,
    "veinticuatro": 24,
    "veinticinco": 25,
    "veintiseis": 26,
    "veintisiete": 27,
    "veintiocho": 28,
    "veintinueve": 29,
}

TENS: dict[str, int] = {
    "treinta": 30,
    "cuarenta": 40,
    "cincuenta": 50,
    "sesenta": 60,
    "setenta": 70,
    "ochenta": 80,
    "noventa": 90,
}

# Expresiones que no son un número exacto pero el corpus usa como magnitud.
# No son cantidades: son modificadores de grado y se etiquetan como
# ``magnitude``, no como ``distance_m``.
DEGREE_WORDS: dict[str, float] = {
    "apenas": 0.10,
    "poquito": 0.15,
    "un poco": 0.15,
    "un poquito": 0.15,
    "algo": 0.25,
    "mas o menos": 0.50,
    "medio": 0.50,
    "media": 0.50,
    "mitad": 0.50,
    "bastante": 0.70,
    "harto": 0.70,
    "casi todo": 0.85,
    "al maximo": 1.00,
    "al tope": 1.00,
    "al fondo": 1.00,
    "todo": 1.00,
}

__all__ = ["DEGREE_WORDS", "SPECIALS", "TEENS", "TENS", "UNITS"]
