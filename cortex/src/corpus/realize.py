"""Enumeración de estructuras y su realización en español.

Este módulo define el espacio de salida como objetos y lo convierte en texto. La
etiqueta se hereda: primero existe la estructura, después la frase que la
expresa. Nunca al revés.

La enumeración es explícita y no genérica por patrón. Un generador que recorre
patrones produce duplicados (varias formas de decir lo mismo) y el conteo de
"estructuras distintas" queda inflado. Acá cada combinación de parámetros se
construye una vez y se deduplica por su clave canónica.

Reglas que el generador respeta y el oráculo verifica:

1. Una cantidad concreta y una magnitud nunca conviven en el mismo comando.
   "avanzá dos metros un poco" no es español.
2. `RETREAT` usa verbos de retirada ("retrocedé", "alejate"); `MOVE_DISTANCE`
   hacia atrás usa "andá para atrás". Sin esa separación la misma frase tendría
   dos etiquetas válidas.
3. Las cantidades se filtran por el rango del contrato: `RETREAT` no puede pedir
   cinco metros.
4. `PATROL` se limita a dos lugares y tres repeticiones por presupuesto de
   corpus; el contrato permite tres lugares y cinco repeticiones.
"""

from __future__ import annotations

import hashlib
import random
import sys
from dataclasses import dataclass, replace
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import spec as spec_module  # noqa: E402

# Valores canónicos que las cabezas del modelo clasifican. El orden importa:
# es el índice de clase y no se cambia sin volver a entrenar.
DISTANCES = (0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0)
STANDOFFS = (0.5, 1.0, 1.5, 2.0)
ANGLES = (45.0, 90.0, 180.0, -45.0, -90.0, -180.0)
HEADINGS = ("north", "south", "east", "west")
MAGNITUDES = ("barely", "little", "half", "plenty", "all")
CONDITIONS = ("none", "until_obstacle", "until_place", "until_heading")
INTENTS = ("COMMAND", "UNDERSPECIFIED", "REJECTED", "OUT_OF_SCOPE")
RELATIONS = ("sequence", "alternative", "conditional")

_HEADING_FORMS = {
    "north": ("el norte", "norte"),
    "south": ("el sur", "sur"),
    "east": ("el este", "este"),
    "west": ("el oeste", "oeste"),
}


@dataclass(frozen=True, slots=True)
class Command:
    skill: str
    place: str | None = None
    places: tuple[str, ...] = ()
    distance_m: float | None = None
    angle_deg: float | None = None
    direction: str | None = None
    standoff_m: float | None = None
    magnitude: str | None = None
    condition: str | None = None
    target: str | None = None
    heading: str | None = None
    repetitions: int | None = None
    mods: tuple[str, ...] = ()

    def key(self) -> tuple:
        return (
            self.skill,
            self.place,
            self.places,
            self.distance_m,
            self.angle_deg,
            self.direction,
            self.standoff_m,
            self.magnitude,
            self.condition,
            self.target,
            self.heading,
            self.repetitions,
            self.mods,
        )

    def as_dict(self) -> dict:
        return {
            "skill": self.skill,
            "place": self.place,
            "places": list(self.places),
            "distance_m": self.distance_m,
            "angle_deg": self.angle_deg,
            "direction": self.direction,
            "standoff_m": self.standoff_m,
            "magnitude": self.magnitude,
            "condition": self.condition,
            "target": self.target,
            "heading": self.heading,
            "repetitions": self.repetitions,
            "mods": list(self.mods),
        }


@dataclass(frozen=True, slots=True)
class Structure:
    intent: str
    n_cmds: int
    relation: str | None
    commands: tuple[Command, ...]

    def key(self) -> tuple:
        return (self.intent, self.n_cmds, self.relation, tuple(c.key() for c in self.commands))

    @property
    def structure_id(self) -> str:
        """Identidad estable y corta. Es la que decide la partición."""
        digest = hashlib.sha1(repr(self.key()).encode("utf-8")).hexdigest()
        return digest[:12]

    @property
    def skills(self) -> tuple[str, ...]:
        return tuple(command.skill for command in self.commands)

    def status(self) -> str:
        """Estado del contrato derivado de la intención, nunca hardcodeado."""
        if self.intent == "OUT_OF_SCOPE":
            return "out_of_scope"
        if self.intent == "REJECTED":
            return "rejected"
        if self.intent == "UNDERSPECIFIED":
            return "review"
        if any(command.place == "__unknown__" for command in self.commands):
            return "review"
        return "accepted"

    def as_dict(self) -> dict:
        return {
            "status": self.status(),
            "n_cmds": self.n_cmds,
            "relation": self.relation,
            "commands": [command.as_dict() for command in self.commands],
        }


def structure_id(structure: Structure) -> str:
    return structure.structure_id


# ---------------------------------------------------------------------------
# Enumeración
# ---------------------------------------------------------------------------


def _subsets(items: tuple[str, ...], max_size: int) -> list[tuple[str, ...]]:
    """Todos los subconjuntos de hasta `max_size`, en el orden declarado."""
    from itertools import combinations

    out: list[tuple[str, ...]] = []
    for size in range(min(max_size, len(items)) + 1):
        out.extend(combinations(items, size))
    return out


def _mod_variants(skill: spec_module.Skill, max_mods: int) -> list[tuple[str, ...]]:
    """Subconjuntos de modificadores sin pares contradictorios.

    `slow` y `fast` no pueden convivir: "andá despacio y rápido" no tiene una
    lectura única y metería ruido de etiqueta en el corpus.
    """
    out: list[tuple[str, ...]] = []
    for subset in _subsets(skill.mods, max_mods):
        if "slow" in subset and "fast" in subset:
            continue
        out.append(subset)
    return out


def _distances(skill: spec_module.Skill) -> list[float]:
    param = skill.params.get("distance_m")
    if not param:
        return []
    low, high = float(param["min"]), float(param["max"])
    return [value for value in DISTANCES if low <= value <= high]


def _commands_for(skill: spec_module.Skill, spec: spec_module.Spec) -> list[Command]:
    """Comandos de una habilidad, sin modificadores todavía."""
    name = skill.name
    out: list[Command] = []
    places = [place.name for place in spec.places]

    if name == "MOVE_DISTANCE":
        for distance in _distances(skill):
            out.append(Command(name, distance_m=distance, direction="forward"))
            out.append(Command(name, distance_m=distance, direction="backward"))
        out.extend(Command(name, magnitude=m) for m in MAGNITUDES)
    elif name == "ROTATE":
        out.extend(Command(name, angle_deg=angle) for angle in ANGLES)
        out.extend(Command(name, magnitude=m) for m in MAGNITUDES)
    elif name == "GOTO":
        out.extend(Command(name, place=place) for place in places)
    elif name == "APPROACH":
        for place in places:
            out.append(Command(name, place=place))
            out.extend(Command(name, place=place, standoff_m=value) for value in STANDOFFS)
            out.extend(Command(name, place=place, magnitude=m) for m in MAGNITUDES)
    elif name == "RETREAT":
        # Sin distancia ni magnitud la orden no es accionable: "retrocedé" a
        # secas es `UNDERSPECIFIED`, no un comando. Ese caso vive en las filas de
        # rechazo, no en el espacio de comandos.
        out.extend(Command(name, distance_m=distance) for distance in _distances(skill))
        out.extend(Command(name, magnitude=m) for m in MAGNITUDES)
    elif name == "MOVE_UNTIL":
        out.append(Command(name, condition="until_obstacle", target="obstacle"))
        out.append(Command(name, condition="until_obstacle", target="wall"))
        out.extend(
            Command(name, condition="until_place", place=place, target="place")
            for place in places
        )
    elif name == "TURN_UNTIL":
        out.extend(
            Command(name, condition="until_place", place=place, target="place")
            for place in places
        )
        out.extend(
            Command(name, condition="until_heading", heading=heading, target="heading")
            for heading in HEADINGS
        )
    elif name == "PATROL":
        # Dos lugares como máximo: tres lugares por cinco repeticiones por ocho
        # combinaciones de modificadores domina el corpus entero y no agrega
        # información nueva.
        lists: list[tuple[str, ...]] = [(first,) for first in places]
        # Rutas de dos lugares: una de cada cuatro combinaciones. Las 90 rutas
        # ordenadas por cinco repeticiones por ocho juegos de modificadores
        # ahogan el resto del catálogo sin aportar estructura nueva.
        pairs = [(first, second) for first in places for second in places if first != second]
        lists += pairs[::4]
        triples = [
            (first, second, third)
            for first in places
            for second in places
            for third in places
            if len({first, second, third}) == 3
        ]
        lists += triples[::83]
        for route in lists:
            for repetitions in (1, 2, 3):
                out.append(Command(name, places=route, repetitions=repetitions))
    elif name in {"RETURN_HOME", "PAUSE", "RESUME", "STOP", "STATUS"}:
        out.append(Command(name))
    else:  # pragma: no cover - el validador de la spec ya lo impide
        raise ValueError(f"habilidad sin enumerador: {name}")
    return out


def enumerate_structures(spec: spec_module.Spec, max_mods: int = 6) -> list[Structure]:
    """Enumera todas las estructuras de un comando, deduplicadas por clave."""
    seen: dict[tuple, Structure] = {}
    for skill in spec.skills.values():
        mods_variants = _mod_variants(skill, max_mods)
        base = _commands_for(skill, spec)
        for command in base:
            for mods in mods_variants:
                candidate = replace(command, mods=mods)
                structure = Structure("COMMAND", 1, None, (candidate,))
                seen.setdefault(structure.key(), structure)
    return sorted(seen.values(), key=lambda item: item.structure_id)


def sample_commands(spec: spec_module.Spec, skill_name: str, count: int, seed: int) -> list[Command]:
    """Una muestra determinista de comandos de una habilidad, sin modificadores."""
    skill = spec.skills[skill_name]
    commands = _commands_for(skill, spec)
    rng = random.Random(f"{seed}:{skill_name}")
    if count >= len(commands):
        return list(commands)
    return rng.sample(commands, count)


def with_mods(command: Command, mods: tuple[str, ...]) -> Command:
    return replace(command, mods=mods)


# ---------------------------------------------------------------------------
# Realización
# ---------------------------------------------------------------------------


def _pick(forms: list[str] | tuple[str, ...], rng: random.Random) -> str:
    return forms[rng.randrange(len(forms))]


def _join_prep_place(prep: str, form: str) -> str:
    """Contracción española: `a` + `el baño` -> `al baño`.

    Cubre también locuciones que terminan en preposición ("de cara a",
    "hasta llegar a"): si la última palabra es `a` o `de`, contrae igual.
    """
    if form.startswith("el "):
        tail = form[3:]
        if prep == "a":
            return f"al {tail}"
        if prep == "de":
            return f"del {tail}"
        if prep.endswith(" a"):
            return f"{prep[:-1]}al {tail}"
        if prep.endswith(" de"):
            return f"{prep[:-2]}del {tail}"
    return f"{prep} {form}"


def _quantity_for(spec: spec_module.Spec, value: float) -> str:
    for item in spec.quantities["QTY_DIST"]:
        if abs(float(item["value"]) - value) < 1e-9:
            return str(item["text"])
    raise ValueError(f"no hay cantidad para {value}")


def _angle_for(spec: spec_module.Spec, angle: float) -> tuple[str, str]:
    """Devuelve (cantidad, sentido). El sentido es `left` o `right`."""
    magnitude = abs(angle)
    for item in spec.quantities["QTY_ANGLE"]:
        if abs(float(item["value"]) - magnitude) < 1e-9:
            return str(item["text"]), ("right" if angle < 0 else "left")
    raise ValueError(f"no hay ángulo para {angle}")


def _degree_for(spec: spec_module.Spec, bucket: str) -> str:
    for item in spec.quantities["DEGREE"]:
        if item["bucket"] == bucket:
            return str(item["text"])
    raise ValueError(f"no hay grado para {bucket}")


def _direction_form(spec: spec_module.Spec, register: str, side: str, rng: random.Random) -> str:
    forms = spec.class_forms("DIR_TURN", register)
    needle = "derecha" if side == "right" else "izquierda"
    wanted = [form for form in forms if needle in form]
    return _pick(wanted or forms, rng)


def _place_form(spec: spec_module.Spec, place_name: str, rng: random.Random, with_article: bool) -> str:
    for place in spec.places:
        if place.name == place_name:
            forms = [form for form in place.forms if (" " in form) == with_article]
            return _pick(forms or place.forms, rng)
    raise ValueError(f"lugar desconocido: {place_name}")


def _compatible(command: Command, pattern: tuple[str, ...]) -> bool:
    """¿Este patrón puede expresar este comando sin agregar ni perder datos?"""
    has_place = bool(command.place or command.places)
    place_count = len(command.places) if command.places else (1 if command.place else 0)
    has_distance = command.distance_m is not None or command.standoff_m is not None
    has_angle = command.angle_deg is not None
    has_magnitude = command.magnitude is not None
    has_condition = command.condition not in (None, "none")
    has_repetitions = command.repetitions is not None and command.repetitions > 1

    if "TURN_AROUND" in pattern:
        # "date la vuelta" solo se usa para +180. Si se permitiera también para
        # -180, la misma frase tendría dos etiquetas y el corpus sería ruido.
        return command.skill == "ROTATE" and command.angle_deg == 180.0
    if ("PLACE" in pattern) != has_place:
        return False
    if pattern.count("PLACE") != place_count and has_place:
        return False
    if ("QTY_DIST" in pattern) != has_distance:
        return False
    if ("QTY_ANGLE" in pattern) != has_angle:
        return False
    if ("DEGREE" in pattern) != has_magnitude:
        return False
    if ("QTY_REP" in pattern) != has_repetitions:
        return False
    # El sentido tiene que estar en la superficie: un comando hacia atrás no se
    # puede realizar con el verbo de avance, y un giro negativo necesita decir
    # hacia dónde. Sin estas dos reglas la etiqueta no es deducible del texto.
    if command.skill == "MOVE_DISTANCE" and command.distance_m is not None:
        if command.direction == "backward" and "VERB_BACK" not in pattern:
            return False
        if command.direction == "forward" and "VERB_BACK" in pattern:
            return False
    if (
        command.skill == "ROTATE"
        and command.angle_deg is not None
        and command.angle_deg < 0
        and "DIR_TURN" not in pattern
    ):
        return False
    if has_condition:
        if command.condition == "until_obstacle":
            wanted = "COND_WALL" if command.target == "wall" else "COND_OBSTACLE"
            return wanted in pattern
        if command.condition == "until_place":
            return "COND_PLACE" in pattern
        if command.condition == "until_heading":
            return "COND_HEADING" in pattern
    return not any(token.startswith("COND_") for token in pattern)


def _patterns_for(spec: spec_module.Spec, command: Command) -> list[tuple[str, ...]]:
    patterns = [p for p in spec.skills[command.skill].patterns if _compatible(command, p)]
    if not patterns:
        raise ValueError(f"{command.skill} sin patrón compatible: {command}")
    return patterns


def _fill_token(
    token: str,
    spec: spec_module.Spec,
    command: Command,
    register: str,
    rng: random.Random,
) -> str:
    if token.startswith("VERB_") or token in {"TURN_AROUND", "HOME", "POLITE", "REL_AND", "REL_OR"}:
        forms = spec.class_forms(token, register)
        if not forms:
            forms = spec.classes[token]["neutral"]
        return _pick(forms, rng)
    if token == "PREP_TO":
        return _pick(spec.class_forms("PREP_TO", register), rng)
    if token == "DIR_FWD":
        return _pick(spec.class_forms("DIR_FWD", register), rng)
    if token == "QTY_DIST":
        if command.standoff_m is not None:
            return f"a {_quantity_for(spec, command.standoff_m)} de distancia"
        return _quantity_for(spec, float(command.distance_m))
    if token == "QTY_ANGLE":
        quantity, _ = _angle_for(spec, float(command.angle_deg))
        return quantity
    if token == "QTY_REP":
        for item in spec.quantities["QTY_REP"]:
            if int(item["value"]) == int(command.repetitions or 1):
                return str(item["text"])
        return str(command.repetitions)
    if token == "DEGREE":
        return _degree_for(spec, str(command.magnitude))
    if token == "DIR_TURN":
        if command.angle_deg is None or command.angle_deg == 0:
            return _pick(spec.class_forms("DIR_TURN", register), rng)
        return _direction_form(spec, register, "right" if command.angle_deg < 0 else "left", rng)
    if token == "COND_OBSTACLE":
        return _pick(spec.class_forms("COND_OBSTACLE", register), rng)
    if token == "COND_WALL":
        return _pick(spec.class_forms("COND_WALL", register), rng)
    if token == "COND_PLACE":
        return _pick(spec.class_forms("COND_PLACE", register), rng)
    if token == "COND_HEADING":
        return _pick(spec.class_forms("COND_HEADING", register), rng)
    if token == "HEADING":
        return _pick(_HEADING_FORMS[str(command.heading)], rng)
    raise ValueError(f"token sin realizador: {token}")


def _realize_command(
    spec: spec_module.Spec,
    command: Command,
    register: str,
    rng: random.Random,
) -> str:
    pattern = _pick(_patterns_for(spec, command), rng)
    words: list[str] = []
    pending: str | None = None
    place_ordinal = 0

    for token in pattern:
        if token in {"PREP_TO", "COND_PLACE", "COND_HEADING"}:
            if pending:
                words.append(pending)
            pending = _fill_token(token, spec, command, register, rng)
            continue
        if token in {"PLACE", "HOME"}:
            if token == "PLACE":
                names = command.places if command.places else (str(command.place),)
                name = names[min(place_ordinal, len(names) - 1)]
                form = _place_form(spec, name, rng, with_article=True)
                place_ordinal += 1
            else:
                # `HOME` es un sintagma nominal ("el inicio", "la base") y
                # contrae igual que un lugar: "vuelve al inicio", no "a el".
                form = _pick(spec.class_forms("HOME", register), rng)
            if pending:
                words.append(_join_prep_place(pending, form))
                pending = None
            else:
                words.append(form)
            continue
        if pending:
            words.append(pending)
            pending = None
        words.append(_fill_token(token, spec, command, register, rng))

    if pending:
        words.append(pending)

    if command.mods:
        mods = [_pick(spec.mod_forms(name, register), rng) for name in command.mods]
        words.append(" y ".join(mods))

    return " ".join(part for part in words if part).strip()


def _relation_connector(spec: spec_module.Spec, relation: str, register: str, rng: random.Random) -> str:
    if relation == "sequence":
        return _pick(spec.class_forms("REL_AND", register), rng)
    if relation == "alternative":
        return _pick(spec.class_forms("REL_OR", register), rng)
    if relation == "conditional":
        return _pick(spec.class_forms("REL_IF", register), rng)
    raise ValueError(f"relación desconocida: {relation}")


def realize_with_clauses(
    spec: spec_module.Spec,
    structure: Structure,
    register: str = "neutral",
    variant: int = 0,
) -> tuple[str, list[str]]:
    """Devuelve la frase y las cláusulas que la componen.

    Las cláusulas son la unidad de binding: cada comando se codifica con la suya,
    así que el modelo no puede intercambiar el lugar de un comando con el de
    otro. El generador las conoce; no hay que adivinarlas al entrenar.
    """
    if structure.n_cmds == 0 or not structure.commands:
        raise ValueError("una estructura sin comandos no se realiza")
    rng = random.Random(f"{structure.structure_id}:{register}:{variant}")
    clauses = [_realize_command(spec, command, register, rng) for command in structure.commands]

    if len(clauses) == 1:
        return clauses[0], clauses

    relation = structure.relation or "sequence"
    if relation == "conditional" and len(clauses) == 2:
        first = _relation_connector(spec, "conditional", register, rng)
        clauses = [f"{first} {clauses[0]}", f"si no {clauses[1]}"]
        return " ".join(clauses), clauses

    connector = _relation_connector(
        spec, relation if relation != "conditional" else "sequence", register, rng
    )
    # Cada cláusula lleva su conector. El modelo necesita «y», «o» o «si no»
    # para predecir la relación; si se descartaran al partir, la cabeza de
    # relación no tendría ninguna señal.
    clauses = [clauses[0], *(f"{connector} {clause}" for clause in clauses[1:])]
    return " ".join(clauses), clauses


def realize(
    spec: spec_module.Spec,
    structure: Structure,
    register: str = "neutral",
    variant: int = 0,
) -> str:
    """Convierte una estructura en una frase. Determinista por (estructura, registro, variante)."""
    return realize_with_clauses(spec, structure, register, variant)[0]


def realize_elliptical(
    spec: spec_module.Spec,
    structure: Structure,
    register: str = "neutral",
    variant: int = 0,
    with_preposition: bool = True,
) -> str:
    """Segundo turno: omite el verbo y deja solo el complemento.

    "ve a la cocina" + "y después al baño". El modelo recibe el turno anterior
    como contexto y tiene que resolver la elipsis. Con `with_preposition=False`
    se omite también la preposición ("y el baño"), como en el habla rápida.
    """
    if structure.n_cmds != 1:
        raise ValueError("la elipsis se genera sobre un comando")
    command = structure.commands[0]
    rng = random.Random(f"ellipsis:{structure.structure_id}:{register}:{variant}")
    connector = _relation_connector(spec, "sequence", register, rng)
    if command.place:
        form = _place_form(spec, command.place, rng, with_article=True)
        complement = _join_prep_place("a", form) if with_preposition else form
        return f"{connector} {complement}"
    if command.places:
        forms = [_place_form(spec, name, rng, with_article=True) for name in command.places]
        return f"{connector} " + " y ".join(
            _join_prep_place("a", form) if with_preposition else form
            for form in forms
        )
    # La elipsis no es solo de lugar: "y después dos metros" o "y después
    # noventa grados a la izquierda" también omiten el verbo.
    if command.distance_m is not None:
        return f"{connector} {_quantity_for(spec, command.distance_m)}"
    if command.angle_deg is not None:
        quantity, _ = _angle_for(spec, command.angle_deg)
        side = _direction_form(spec, register, "right" if command.angle_deg < 0 else "left", rng)
        return f"{connector} {quantity} {side}"
    if command.heading:
        form = _pick(_HEADING_FORMS[str(command.heading)], rng)
        return f"{connector} {_join_prep_place('a', form)}"
    if command.magnitude:
        return f"{connector} {_degree_for(spec, command.magnitude)}"
    return f"{connector} {_realize_command(spec, command, register, rng)}"


def realize_coordinated(
    spec: spec_module.Spec,
    first: Command,
    second: Command,
    register: str = "neutral",
    variant: int = 0,
    with_preposition: bool = True,
) -> tuple[str, list[str]]:
    """Dos comandos en una sola frase con el verbo del segundo elidido.

    «ve a la cocina y al baño» / «ve a la cocina y el baño». La estructura sigue
    siendo una secuencia de dos comandos; lo que cambia es la superficie.
    """
    single = Structure("COMMAND", 1, None, (first,))
    first_text, _ = realize_with_clauses(spec, single, register, variant)
    complement = realize_elliptical(
        spec,
        Structure("COMMAND", 1, None, (second,)),
        register,
        variant,
        with_preposition=with_preposition,
    )
    return f"{first_text} {complement}", [first_text, complement]


__all__ = [
    "ANGLES",
    "CONDITIONS",
    "DISTANCES",
    "HEADINGS",
    "INTENTS",
    "MAGNITUDES",
    "RELATIONS",
    "STANDOFFS",
    "Command",
    "Structure",
    "enumerate_structures",
    "realize",
    "realize_coordinated",
    "realize_elliptical",
    "realize_with_clauses",
    "sample_commands",
    "with_mods",
]
