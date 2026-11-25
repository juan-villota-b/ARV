"""Conjugación y lematización del español para el corpus de CORTEX.

El vocabulario del modelo es chico a propósito. Para que "avanzá", "avanza" y
"avanzar" no gasten tres entradas distintas, el corpus pasa cada token por esta
tabla y lo reduce a su infinitivo antes de construir el vocabulario.

Dos cosas que este módulo **no** hace, y es deliberado:

- No pliega sustantivos. Los nombres de lugar los resuelve el gazetteer del
  sitio y el modelo los ve enmascarados como ``<PLACE>``; los nombres de
  dispositivo no existen en este dominio.
- No emite tablas en C. La implementación en firmware es una fase posterior y,
  cuando llegue, se generará desde acá sin duplicar la lógica.

Las formas están normalizadas sin tildes porque entran después de
``text.normalize``.
"""

from __future__ import annotations

from collections.abc import Iterable

# (infinitivo, forma canónica, irregularidades)
#
# ``canon`` es la forma que el corpus usa como representativa del verbo; sirve
# para leer las tablas de referencia. Las irregularidades se declaran como
# raíces: ``{"pres": "enciend"}`` significa que el presente se construye sobre
# esa raíz en vez de la del infinitivo.
VERBS: list[dict[str, str]] = [
    # Movimiento
    {"inf": "avanzar", "canon": "avanza", "pret": "avanc"},
    {"inf": "retroceder", "canon": "retrocede"},
    {"inf": "caminar", "canon": "camina"},
    {"inf": "andar", "canon": "anda", "pres": "and", "pret": "anduv"},
    {"inf": "ir", "canon": "ve", "pres": "v", "pret": "fu"},
    {"inf": "mover", "canon": "mueve", "pres": "muev"},
    {"inf": "girar", "canon": "gira"},
    {"inf": "rotar", "canon": "rota"},
    {"inf": "dirigir", "canon": "dirige", "pres": "dirij"},
    {"inf": "acercar", "canon": "acerca", "pret": "acerc"},
    {"inf": "alejar", "canon": "aleja"},
    {"inf": "llegar", "canon": "llega", "pret": "lleg"},
    {"inf": "volver", "canon": "vuelve", "pres": "vuelv", "part": "vuelto"},
    {"inf": "regresar", "canon": "regresa"},
    {"inf": "subir", "canon": "sube"},
    {"inf": "bajar", "canon": "baja"},
    # Control
    {"inf": "parar", "canon": "para"},
    {"inf": "detener", "canon": "deten", "pres": "detien", "subj": "deteng", "pret": "detuv"},
    {"inf": "frenar", "canon": "frena"},
    {"inf": "pausar", "canon": "pausa"},
    {"inf": "reanudar", "canon": "reanuda"},
    {"inf": "continuar", "canon": "continua", "pres": "continu"},
    {"inf": "seguir", "canon": "sigue", "pres": "sigu", "pret": "sigu"},
    {"inf": "esperar", "canon": "espera"},
    {"inf": "cancelar", "canon": "cancela"},
    # Tareas
    {"inf": "patrullar", "canon": "patrulla"},
    {"inf": "recorrer", "canon": "recorre"},
    {"inf": "repetir", "canon": "repite", "pres": "repit", "pret": "repit"},
    {"inf": "empezar", "canon": "empieza", "pres": "empiez", "pret": "empec"},
    {"inf": "terminar", "canon": "termina"},
    # Consulta
    {"inf": "mirar", "canon": "mira"},
    {"inf": "ver", "canon": "ve", "part": "visto"},
    {"inf": "consultar", "canon": "consulta"},
    {"inf": "medir", "canon": "mide", "pres": "mid", "pret": "mid"},
    {"inf": "decir", "canon": "decime", "pres": "dec", "pret": "dij"},
    {"inf": "mostrar", "canon": "muestra", "pres": "muestr"},
    {"inf": "reportar", "canon": "reporta"},
    # Modales (aparecen en cortesía: "¿podés ir a la cocina?")
    {"inf": "poder", "canon": "podes", "pres": "pod", "pret": "pud"},
    {"inf": "querer", "canon": "quieres", "pres": "quier", "pret": "quis"},
    {"inf": "deber", "canon": "debes"},
    {"inf": "hacer", "canon": "hace", "pres": "hac", "pret": "hic"},
]

_PRESENT = {
    "ar": ("o", "as", "a", "amos", "ais", "an"),
    "er": ("o", "es", "e", "emos", "eis", "en"),
    "ir": ("o", "es", "e", "imos", "is", "en"),
}
_SUBJUNCTIVE = {
    "ar": ("e", "es", "e", "emos", "eis", "en"),
    "er": ("a", "as", "a", "amos", "ais", "an"),
    "ir": ("a", "as", "a", "amos", "ais", "an"),
}
_PRETERITE = {
    "ar": ("e", "aste", "o", "amos", "asteis", "aron"),
    "er": ("i", "iste", "io", "imos", "isteis", "ieron"),
    "ir": ("i", "iste", "io", "imos", "isteis", "ieron"),
}
_IMPERFECT = {
    "ar": ("aba", "abas", "aba", "abamos", "abais", "aban"),
    "er": ("ia", "ias", "ia", "iamos", "iais", "ian"),
    "ir": ("ia", "ias", "ia", "iamos", "iais", "ian"),
}
_FUTURE = {
    "ar": ("are", "aras", "ara", "aremos", "areis", "aran"),
    "er": ("ere", "eras", "era", "eremos", "ereis", "eran"),
    "ir": ("ire", "iras", "ira", "iremos", "ireis", "iran"),
}

# Imperativo. El corpus usa voseo ("avanzá", "volvé") y tuteo ("avanza"),
# y las dos formas tienen que reducirse al mismo lema.
_IMPERATIVE_TU = {"ar": "a", "er": "e", "ir": "e"}
_IMPERATIVE_VOS = {"ar": "a", "er": "e", "ir": "e"}

_GERUND = {"ar": "ando", "er": "iendo", "ir": "iendo"}
_PARTICIPLE = {"ar": "ado", "er": "ido", "ir": "ido"}

# El voseo imperativo de los verbos en -ar lleva tilde en la última sílaba, pero
# `normalize` la quita antes de llegar acá; la forma ya está sin tilde.
_IRREGULAR_FORMS: dict[str, tuple[str, ...]] = {
    "ir": ("ve", "anda", "vaya", "vamos", "vas", "van", "fue", "fui", "ido"),
    "andar": ("anda", "ande", "andas", "andan", "anduvo"),
    "ver": ("ve", "vea", "ves", "ven", "vio", "visto"),
    "decir": ("decime", "decir", "dice", "dicen", "dijo", "dicho"),
    "hacer": ("hace", "hacen", "hizo", "hecho"),
    "poder": ("podes", "puede", "pueden", "pudo"),
    "querer": ("queres", "quiere", "quieren", "quiso"),
    "volver": ("vuelve", "vuelven", "volvio", "vuelto"),
    "mover": ("mueve", "mueven", "movio"),
    "seguir": ("sigue", "siguen", "siguio"),
    "detener": ("detiene", "detienen", "detuvo", "detenido"),
}


def _stem_and_ending(infinitive: str) -> tuple[str, str]:
    return infinitive[:-2], infinitive[-2:]


def conjugate(verb: dict[str, str]) -> set[str]:
    """Devuelve todas las formas flexivas de un verbo, sin tildes."""
    infinitive = verb["inf"]
    stem, ending = _stem_and_ending(infinitive)
    forms: set[str] = {infinitive}

    present_stem = verb.get("pres", stem)
    subjunctive_stem = verb.get("subj", present_stem)
    preterite_stem = verb.get("pret", stem)

    for suffix in _PRESENT[ending]:
        forms.add(present_stem + suffix)
    for suffix in _SUBJUNCTIVE[ending]:
        forms.add(subjunctive_stem + suffix)
    for suffix in _PRETERITE[ending]:
        forms.add(preterite_stem + suffix)
    for suffix in _IMPERFECT[ending]:
        forms.add(stem + suffix)
    for suffix in _FUTURE[ending]:
        forms.add(infinitive + suffix)

    forms.add(stem + _IMPERATIVE_TU[ending])
    forms.add(stem + _IMPERATIVE_VOS[ending])
    forms.add(stem + _GERUND[ending])
    forms.add(stem + verb.get("part", _PARTICIPLE[ending]))

    forms.update(_IRREGULAR_FORMS.get(infinitive, ()))
    return forms


def build_table(verbs: Iterable[dict[str, str]] | None = None) -> dict[str, str]:
    """Mapea cada forma flexiva al infinitivo del verbo."""
    table: dict[str, str] = {}
    for verb in verbs if verbs is not None else VERBS:
        for form in conjugate(verb):
            table.setdefault(form, verb["inf"])
    return table


LEMMAS: dict[str, str] = build_table()


def lemma_of(token: str) -> str | None:
    """Devuelve el infinitivo del token, o ``None`` si no es una forma conocida."""
    return LEMMAS.get(token)


def resolve(token: str, index: dict[str, int], fallback: int) -> int:
    """Busca el token exacto; si no está, su lema; si tampoco, ``fallback``."""
    exact = index.get(token)
    if exact is not None:
        return exact
    lemma = LEMMAS.get(token)
    if lemma is not None:
        found = index.get(lemma)
        if found is not None:
            return found
    return fallback
