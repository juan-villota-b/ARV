"""Construcción del corpus: enumera estructuras, las realiza, las perturba y
verifica la cobertura antes de escribir nada.

El dataset es el activo del proyecto. Este módulo no entrena: produce las filas,
las pasa por el oráculo, elimina duplicados entre particiones y escribe un
reporte con la cuenta de cada celda. Si una celda no llega al mínimo, el reporte
lo dice y `--strict` corta la generación.

Uso:
    python -m src.corpus.build --config configs/corpus.toml
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import oracle, perturb  # noqa: E402
from corpus import realize as realize_module  # noqa: E402
from corpus import spec as spec_module  # noqa: E402
from text import normalize  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_CONFIG: dict = {
    "seed": 2026,
    "max_mods": 3,
    "train_variants": 4,
    "eval_variants": 1,
    "multi_pairs": 8,
    "multi_triples": 800,
    "ellipsis_fraction": 0.9,
    "perturb_fraction": 0.35,
    "small_skill_max": 4,
}

MINIMA = {
    "skill_mod": 30,
    "skill_condition": 20,
    "skill_place": 10,
    "magnitude_skill": 20,
    "relation_n_cmds": 80,
    "rejection_reason": 120,
}

REJECTED_VERBS = (
    "abre", "cierra", "agarra", "suelta", "sube", "baja",
    "enciende", "apaga", "limpia", "carga", "empuja", "jala",
)
REJECTED_OBJECTS = (
    "la puerta", "la ventana", "la caja", "el vaso", "la luz",
    "el ventilador", "las escaleras", "el libro", "la silla", "la mesa",
)
OUT_OF_SCOPE = (
    "cuéntame un chiste", "qué hora es", "cómo estás", "pon música",
    "qué día es hoy", "háblame del clima", "cuánto vale el dólar",
    "dime un dato curioso", "cómo te llamas", "qué comes",
    "traduce esta frase", "escribe un correo", "resume la reunión",
    "busca en internet", "cuál es la capital de Francia", "canta una canción",
    "cuéntame sobre tu día", "qué opinas del fútbol", "dame una receta",
    "cómo se dice hola en inglés", "explícame la relatividad",
    "qué película recomiendas", "cuántos años tienes", "dónde vives",
)
OUT_OF_SCOPE_PREFIXES = ("", "oye, ", "dime, ")
UNKNOWN_PLACES = (
    "el garaje", "la terraza", "el sótano", "el balcón", "la azotea",
    "la bodega", "la piscina", "el mirador", "el ático", "el jardín trasero",
)
UNDERSPECIFIED = (
    "muévete", "anda", "gira", "avanza", "retrocede", "ve",
    "camina", "sigue", "para", "espera", "patrulla", "acércate",
    "muévase", "avance", "gire", "retroceda", "vaya", "camine",
    "siga", "pare", "espere", "patrulle", "acérquese", "desplácese",
)
POLITE_FORMS = ("", " por favor", " porfa")


def split_for(structure_id: str) -> str:
    """Partición por identidad de estructura: estable y reproducible."""
    value = int(hashlib.sha1(structure_id.encode("utf-8")).hexdigest()[:8], 16) % 100
    if value < 80:
        return "train"
    if value < 90:
        return "dev"
    return "test"


def status_for(intent: str, structure: realize_module.Structure) -> str:
    if intent == "OUT_OF_SCOPE":
        return "out_of_scope"
    if intent == "REJECTED":
        return "rejected"
    if intent == "UNDERSPECIFIED":
        return "review"
    if any(command.place == oracle.UNKNOWN_PLACE for command in structure.commands):
        return "review"
    return "accepted"


def _row(
    text: str,
    intent: str,
    structure: realize_module.Structure,
    split: str,
    source: str,
    family: str,
    register: str,
    prev: str | None = None,
    clauses: list[str] | None = None,
) -> dict:
    return {
        "text": text,
        "clauses": clauses or [],
        "prev": prev,
        "intent": intent,
        "status": status_for(intent, structure),
        "structure": structure.as_dict(),
        "family": family,
        "source": source,
        "structure_id": structure.structure_id,
        "split": split,
        "register": register,
    }


def assign_single_splits(structures: list[realize_module.Structure], small_max: int) -> dict[str, str]:
    """Asigna partición por habilidad para que ninguna quede sin dev ni test."""
    by_skill: dict[str, list[realize_module.Structure]] = defaultdict(list)
    for structure in structures:
        by_skill[structure.commands[0].skill].append(structure)

    out: dict[str, str] = {}
    for items in by_skill.values():
        ordered = sorted(items, key=lambda item: item.structure_id)
        count = len(ordered)
        if count <= small_max:
            for structure in ordered:
                out[structure.structure_id] = "train"
            continue
        n_dev = max(1, round(count * 0.10))
        n_test = max(1, round(count * 0.10))
        n_train = count - n_dev - n_test
        for index, structure in enumerate(ordered):
            if index < n_train:
                out[structure.structure_id] = "train"
            elif index < n_train + n_dev:
                out[structure.structure_id] = "dev"
            else:
                out[structure.structure_id] = "test"
    return out


def _realizations(
    spec: spec_module.Spec,
    structure: realize_module.Structure,
    variants: int,
    registers: tuple[str, ...] | None = None,
) -> list[tuple[str, str, list[str]]]:
    out: list[tuple[str, str, list[str]]] = []
    for register in registers or spec.registers:
        for variant in range(variants):
            text, clauses = realize_module.realize_with_clauses(
                spec, structure, register, variant
            )
            out.append((register, text, clauses))
    return out


def build_single(spec, structures, config) -> list[dict]:
    splits = assign_single_splits(structures, int(config["small_skill_max"]))
    rows: list[dict] = []
    for structure in structures:
        split = splits[structure.structure_id]
        variants = int(config["train_variants"]) if split == "train" else int(config["eval_variants"])
        family = f"single:{structure.commands[0].skill}"
        for register, text, clauses in _realizations(spec, structure, variants):
            rows.append(
                _row(
                    text, "COMMAND", structure, split, "grammar", family, register,
                    clauses=clauses,
                )
            )
    return rows


def build_multi(spec, config) -> list[dict]:
    pairs = int(config["multi_pairs"])
    seed = int(config["seed"])
    rows: list[dict] = []
    names = sorted(spec.skills)
    skills_with_mods = [name for name in names if spec.skills[name].mods]

    for left in names:
        for right in names:
            left_commands = realize_module.sample_commands(spec, left, pairs, seed)
            right_commands = realize_module.sample_commands(spec, right, pairs, seed + 1)
            for relation in realize_module.RELATIONS:
                for index in range(pairs):
                    first = left_commands[index % len(left_commands)]
                    second = right_commands[index % len(right_commands)]
                    rng = random.Random(f"{seed}:{left}:{right}:{relation}:{index}")
                    if left in skills_with_mods:
                        mods = tuple(sorted(rng.sample(spec.skills[left].mods, k=min(1, len(spec.skills[left].mods)))))
                        first = realize_module.with_mods(first, mods)
                    if right in skills_with_mods:
                        mods = tuple(sorted(rng.sample(spec.skills[right].mods, k=min(1, len(spec.skills[right].mods)))))
                        second = realize_module.with_mods(second, mods)
                    structure = realize_module.Structure("COMMAND", 2, relation, (first, second))
                    split = split_for(structure.structure_id)
                    variants = int(config["train_variants"]) if split == "train" else int(config["eval_variants"])
                    family = f"pair:{left}:{right}:{relation}"
                    for register, text, clauses in _realizations(spec, structure, variants):
                        rows.append(
                            _row(
                                text, "COMMAND", structure, split, "multi", family,
                                register, clauses=clauses,
                            )
                        )
    for name in names:
        same = realize_module.sample_commands(spec, name, pairs + 1, seed + 7)
        for index in range(min(pairs, max(0, len(same) - 1))):
            first = same[index]
            second = same[(index + 1) % len(same)]
            if first.place == second.place and first.places == second.places and first.distance_m == second.distance_m and first.angle_deg == second.angle_deg:
                continue
            structure = realize_module.Structure("COMMAND", 2, "sequence", (first, second))
            split = split_for(structure.structure_id)
            variants = int(config["train_variants"]) if split == "train" else int(config["eval_variants"])
            for register, text, clauses in _realizations(spec, structure, variants):
                rows.append(
                    _row(
                        text, "COMMAND", structure, split, "multi", f"same:{name}",
                        register, clauses=clauses,
                    )
                )

    triples = int(config["multi_triples"])
    rng = random.Random(f"triples:{seed}")
    for _ in range(triples):
        chosen = [rng.choice(names) for _ in range(3)]
        relation = rng.choice(("sequence", "alternative"))
        commands = []
        for position, skill_name in enumerate(chosen):
            command = rng.choice(realize_module.sample_commands(spec, skill_name, 4, seed + position))
            if spec.skills[skill_name].mods and rng.random() < 0.5:
                mods = tuple(sorted(rng.sample(spec.skills[skill_name].mods, k=1)))
                command = realize_module.with_mods(command, mods)
            commands.append(command)
        structure = realize_module.Structure("COMMAND", 3, relation, tuple(commands))
        split = split_for(structure.structure_id)
        variants = int(config["train_variants"]) if split == "train" else int(config["eval_variants"])
        family = f"triple:{'-'.join(chosen)}:{relation}"
        for register, text, clauses in _realizations(spec, structure, variants):
            rows.append(
                _row(
                    text, "COMMAND", structure, split, "multi", family, register,
                    clauses=clauses,
                )
            )
    return rows


def build_rejections(spec, config) -> list[dict]:
    rows: list[dict] = []

    def emit(text: str, intent: str, structure: realize_module.Structure, family: str, register: str) -> None:
        split = split_for(f"{family}:{normalize(text)}")
        rows.append(_row(text, intent, structure, split, "reject", family, register))

    for verb in REJECTED_VERBS:
        for obj in REJECTED_OBJECTS:
            for polite in POLITE_FORMS:
                text = f"{verb} {obj}{polite}"
                structure = realize_module.Structure(intent="REJECTED", n_cmds=0, relation=None, commands=())
                emit(text, "REJECTED", structure, "reject:skill", "neutral")

    out_structure = realize_module.Structure(intent="OUT_OF_SCOPE", n_cmds=0, relation=None, commands=())
    for base in OUT_OF_SCOPE:
        for prefix in OUT_OF_SCOPE_PREFIXES:
            for polite in POLITE_FORMS:
                emit(f"{prefix}{base}{polite}", "OUT_OF_SCOPE", out_structure, "reject:scope", "neutral")

    for place in UNKNOWN_PLACES:
        for verb in ("ve", "anda", "dirígete", "vaya", "llegue", "camina"):
            for polite in POLITE_FORMS:
                command = realize_module.Command("GOTO", place=oracle.UNKNOWN_PLACE)
                structure = realize_module.Structure("COMMAND", 1, None, (command,))
                contracted = f"al {place[3:]}" if place.startswith("el ") else f"a {place}"
                emit(f"{verb} {contracted}{polite}", "COMMAND", structure, "reject:unknown_place", "neutral")

    under_structure = realize_module.Structure(intent="UNDERSPECIFIED", n_cmds=0, relation=None, commands=())
    for base in UNDERSPECIFIED:
        for prefix in ("", "robot, "):
            for polite in POLITE_FORMS:
                emit(
                    f"{prefix}{base}{polite}",
                    "UNDERSPECIFIED",
                    under_structure,
                    "reject:underspecified",
                    "neutral",
                )

    return rows


# ---------------------------------------------------------------------------
# Ambigüedad compleja, contradicciones y valores nuevos
# ---------------------------------------------------------------------------

AMBIGUOUS_UNDERSPECIFIED = (
    "ve a la cocina o al baño",
    "anda a la sala o al comedor",
    "dirígete al patio o a la entrada",
    "gira 90 grados",
    "gira a un lado",
    "avanza hacia un lado",
    "muévete para allá",
    "avanza un poco o bastante",
    "gira 90 o 180 grados",
    "ve al lugar de antes",
    "ve al lugar donde estabas",
    "haz lo mismo que antes",
    "haz lo de recién",
    "acércate a la mesa",
    "ve a la puerta",
    "avanza hasta la silla",
    "patrulla la oficina y el garaje",
    "patrulla por ahí",
    "avanza y gira",
    "ve y gira",
    "si hay un obstáculo",
    "cuando llegues a la cocina",
    "si está libre",
    "no sé a dónde ir",
    "no estoy seguro",
    "lo que sea",
    "da igual",
    "ve a la cocina o a la sala o al baño",
    "avanza 6 metros",
    "gira 200 grados",
    "acércate a 3 metros de la cocina",
    "patrulla la sala 10 veces",
    "avanza -2 metros",
)

AMBIGUOUS_REJECTED = (
    "avanza y retrocede a la vez",
    "detente pero avanza",
    "gira a la izquierda y a la derecha al mismo tiempo",
    "avanza dos metros y quédate exactamente donde estás",
    "ve al patio y no te muevas de aquí",
    "avanza y detente simultáneamente",
    "vuelve a casa sin salir de la cocina",
    "retrocede y avanza hacia adelante en el mismo instante",
    "pausa y sigue al mismo tiempo",
    "ve a la cocina y a la sala sin moverte",
    "sube las escaleras",
    "baja por el ascensor",
    "abre la puerta",
    "cierra la ventana",
    "apaga la luz",
    "enciende el ventilador",
    "carga la caja",
    "empuja la silla",
    "jala la mesa",
    "agarra el vaso",
    "suelta el libro",
)

AMBIGUOUS_OOS = (
    "cuéntame un chiste",
    "qué hora es",
    "cómo estás",
    "pon música",
    "qué día es hoy",
    "háblame del clima",
    "cuánto vale el dólar",
    "dime un dato curioso",
    "cómo te llamas",
    "qué comes",
    "traduce esta frase",
    "escribe un correo",
    "resume la reunión",
    "busca en internet",
    "cuál es la capital de Francia",
    "canta una canción",
    "cuéntame sobre tu día",
    "qué opinas del fútbol",
    "dame una receta",
    "cómo se dice hola en inglés",
    "explícame la relatividad",
    "qué película recomiendas",
    "cuántos años tienes",
    "dónde vives",
    "prepara un café",
    "barre el piso de la cocina",
    "lava los platos",
    "compra pan",
    "llama a mi mamá",
    "ponme música",
)

CONDITIONAL_PAIRS = (
    ("si hay un obstáculo", "cuando lo superes"),
    ("si el pasillo está libre", "cuando esté ocupado"),
    ("si hay alguien en la sala", "cuando se vaya"),
    ("si la puerta está cerrada", "cuando se abra"),
    ("cuando llegues a la cocina", "cuando salgas"),
    ("cuando estés en el pasillo", "cuando llegues"),
    ("si el patio está ocupado", "cuando se desocupe"),
    ("si hay viento", "cuando pare"),
    ("si está oscuro", "cuando haya luz"),
    ("si el camino está despejado", "cuando haya un obstáculo"),
)

CONDITIONAL_ACTIONS = (
    (realize_module.Command("STOP"), realize_module.Command("ROTATE", angle_deg=-90.0)),
    (realize_module.Command("STOP"), realize_module.Command("ROTATE", angle_deg=90.0)),
    (
        realize_module.Command("MOVE_DISTANCE", distance_m=1.0, direction="forward"),
        realize_module.Command("ROTATE", angle_deg=90.0),
    ),
    (
        realize_module.Command("MOVE_DISTANCE", distance_m=2.0, direction="forward"),
        realize_module.Command("ROTATE", angle_deg=-45.0),
    ),
    (realize_module.Command("GOTO", place="cocina"), realize_module.Command("PAUSE")),
    (realize_module.Command("GOTO", place="sala"), realize_module.Command("STATUS")),
    (
        realize_module.Command("APPROACH", place="bano", standoff_m=0.5),
        realize_module.Command("GOTO", place="entrada"),
    ),
    (
        realize_module.Command("PATROL", places=("pasillo",), repetitions=2),
        realize_module.Command("RETURN_HOME"),
    ),
    (
        realize_module.Command("MOVE_UNTIL", condition="until_obstacle", target="wall"),
        realize_module.Command("ROTATE", angle_deg=90.0),
    ),
    (
        realize_module.Command(
            "TURN_UNTIL", condition="until_heading", heading="north", target="heading"
        ),
        realize_module.Command("MOVE_DISTANCE", distance_m=1.0, direction="forward"),
    ),
)

VALUE_DISTANCES = (0.05, 0.1, 0.25, 0.75, 1.25, 1.75, 2.5, 3.5, 4.5)
VALUE_ANGLES = (15.0, 30.0, 60.0, 120.0, 135.0)
VALUE_STANDOFFS = (0.2, 0.3, 0.75, 1.25, 1.75)
VALUE_REPETITIONS = (4, 5)


def build_ambiguous(spec, config) -> list[dict]:
    rows: list[dict] = []

    def emit(text: str, intent: str, family: str) -> None:
        split = split_for(f"{family}:{normalize(text)}")
        structure = realize_module.Structure(intent, 0, None, ())
        rows.append(_row(text, intent, structure, split, "ambiguous", family, "neutral"))

    for base in AMBIGUOUS_UNDERSPECIFIED:
        for prefix in ("", "robot, "):
            for polite in POLITE_FORMS:
                emit(f"{prefix}{base}{polite}", "UNDERSPECIFIED", "ambiguous:under")
    for base in AMBIGUOUS_REJECTED:
        for prefix in ("", "robot, "):
            for polite in POLITE_FORMS:
                emit(f"{prefix}{base}{polite}", "REJECTED", "ambiguous:rejected")
    for base in AMBIGUOUS_OOS:
        for prefix in ("", "oye, ", "dime, "):
            for polite in POLITE_FORMS:
                emit(f"{prefix}{base}{polite}", "OUT_OF_SCOPE", "ambiguous:scope")
    return rows


def build_conditional(spec, config) -> list[dict]:
    rows: list[dict] = []
    for condition, fallback in CONDITIONAL_PAIRS:
        for first, second in CONDITIONAL_ACTIONS:
            structure = realize_module.Structure(
                "COMMAND", 2, "conditional", (first, second)
            )
            split = split_for(structure.structure_id)
            variants = int(config["train_variants"]) if split == "train" else int(config["eval_variants"])
            for register in ("neutral", "colloquial"):
                for variant in range(variants):
                    first_text = realize_module.realize(
                        spec,
                        realize_module.Structure("COMMAND", 1, None, (first,)),
                        register,
                        variant,
                    )
                    second_text = realize_module.realize(
                        spec,
                        realize_module.Structure("COMMAND", 1, None, (second,)),
                        register,
                        variant,
                    )
                    clause0 = f"{condition} {first_text}"
                    clause1 = f"{fallback} {second_text}"
                    text = f"{clause0} {clause1}"
                    rows.append(
                        _row(
                            text,
                            "COMMAND",
                            structure,
                            split,
                            "complex",
                            f"conditional:{condition}",
                            register,
                            clauses=[clause0, clause1],
                        )
                    )
    return rows


def _value_row(spec, command, family: str, config) -> list[dict]:
    structure = realize_module.Structure("COMMAND", 1, None, (command,))
    split = split_for(structure.structure_id)
    variants = int(config["train_variants"]) if split == "train" else int(config["eval_variants"])
    rows: list[dict] = []
    for register in ("neutral", "colloquial"):
        for variant in range(variants):
            text, clauses = realize_module.realize_with_clauses(
                spec, structure, register, variant
            )
            rows.append(
                _row(
                    text,
                    "COMMAND",
                    structure,
                    split,
                    "value",
                    family,
                    register,
                    clauses=clauses,
                )
            )
    return rows


def build_values(spec, config) -> list[dict]:
    rows: list[dict] = []
    places = [place.name for place in spec.places]

    for distance in VALUE_DISTANCES:
        rows.extend(
            _value_row(
                spec,
                realize_module.Command(
                    "MOVE_DISTANCE", distance_m=distance, direction="forward"
                ),
                f"value:distance:{distance}:forward",
                config,
            )
        )
        rows.extend(
            _value_row(
                spec,
                realize_module.Command(
                    "MOVE_DISTANCE", distance_m=distance, direction="backward"
                ),
                f"value:distance:{distance}:backward",
                config,
            )
        )
        if distance <= 1.0:
            rows.extend(
                _value_row(
                    spec,
                    realize_module.Command("RETREAT", distance_m=distance),
                    f"value:retreat:{distance}",
                    config,
                )
            )

    for angle in VALUE_ANGLES:
        for signed in (angle, -angle):
            rows.extend(
                _value_row(
                    spec,
                    realize_module.Command("ROTATE", angle_deg=signed),
                    f"value:angle:{signed}",
                    config,
                )
            )

    for standoff in VALUE_STANDOFFS:
        for place in places:
            rows.extend(
                _value_row(
                    spec,
                    realize_module.Command("APPROACH", place=place, standoff_m=standoff),
                    f"value:standoff:{standoff}:{place}",
                    config,
                )
            )

    for repetitions in VALUE_REPETITIONS:
        for route in (("sala",), ("cocina", "sala")):
            rows.extend(
                _value_row(
                    spec,
                    realize_module.Command(
                        "PATROL", places=route, repetitions=repetitions
                    ),
                    f"value:patrol:{repetitions}:{'-'.join(route)}",
                    config,
                )
            )

    return rows


def build_coordinated(spec, config) -> list[dict]:
    """Dos GOTO en una frase con el verbo del segundo elidido.

    «ve a la cocina y al baño» (preposición conservada) y «ve a la cocina y el
    baño» (habla rápida). Cubre todas las parejas ordenadas de lugares para que
    la partición por estructura deje formas en test que el modelo no vio.
    """
    places = [place.name for place in spec.places]
    rows: list[dict] = []
    for first_place in places:
        for second_place in places:
            if first_place == second_place:
                continue
            first = realize_module.Command("GOTO", place=first_place)
            second = realize_module.Command("GOTO", place=second_place)
            structure = realize_module.Structure(
                "COMMAND", 2, "sequence", (first, second)
            )
            split = split_for(structure.structure_id)
            variants = (
                int(config["train_variants"])
                if split == "train"
                else int(config["eval_variants"])
            )
            for register in spec.registers:
                for variant in range(variants):
                    for with_preposition in (True, False):
                        text, clauses = realize_module.realize_coordinated(
                            spec,
                            first,
                            second,
                            register,
                            variant,
                            with_preposition=with_preposition,
                        )
                        rows.append(
                            _row(
                                text,
                                "COMMAND",
                                structure,
                                split,
                                "coord",
                                "coord:" + ("prep" if with_preposition else "bare"),
                                register,
                                clauses=clauses,
                            )
                        )
    return rows


def build_ellipsis(spec, rows: list[dict], config) -> list[dict]:
    """Segundo turno con elipsis: el turno anterior va como contexto."""
    fraction = float(config["ellipsis_fraction"])
    rng = random.Random(f"ellipsis:{config['seed']}")
    candidates = [
        row
        for row in rows
        if row["intent"] == "COMMAND"
        and row["structure"]["n_cmds"] == 2
        and len({command["skill"] for command in row["structure"]["commands"]}) == 1
    ]
    rng.shuffle(candidates)
    selected = candidates[: max(1, int(len(candidates) * fraction))]
    out: list[dict] = []
    for position, parent in enumerate(selected):
        commands = parent["structure"]["commands"]
        if len(commands) != 2:
            continue
        first = _command_from_dict(commands[0])
        second = _command_from_dict(commands[1])
        # La elipsis hereda el verbo del turno anterior. Si las dos órdenes son
        # de habilidades distintas, el verbo heredado no corresponde a la
        # segunda y la etiqueta deja de ser deducible del texto.
        if first.skill != second.skill:
            continue
        # La elipsis solo vale si el complemento expresa TODO el comando. Un
        # modificador ("despacio") o un standoff que no se dicen serían etiqueta
        # invisible: el modelo tendría que adivinar lo que el texto no dice.
        if second.mods or second.magnitude or second.standoff_m is not None:
            continue
        if second.skill == "MOVE_DISTANCE" and second.direction != "forward":
            continue
        if second.skill == "PATROL" and int(second.repetitions or 1) != 1:
            continue
        if second.skill in ("MOVE_UNTIL", "TURN_UNTIL"):
            continue
        if second.skill not in (
            "GOTO", "APPROACH", "PATROL", "MOVE_DISTANCE", "RETREAT", "ROTATE"
        ):
            continue
        if (
            second.place is None
            and not second.places
            and second.distance_m is None
            and second.angle_deg is None
            and second.heading is None
        ):
            continue
        structure = realize_module.Structure("COMMAND", 1, "sequence", (second,))
        register = parent["register"]
        prev = realize_module.realize(
            spec, realize_module.Structure("COMMAND", 1, None, (first,)), register, 0
        )
        text = realize_module.realize_elliptical(spec, structure, register, position % 3)
        # La elipsis es una estructura distinta de la del turno anterior: su
        # partición se decide por su propia clave, no por la del padre.
        split = split_for(structure.structure_id)
        out.append(
            _row(
                text, "COMMAND", structure, split, "ellipsis", "ellipsis", register,
                prev=prev, clauses=[text],
            )
        )
    return out


def _command_from_dict(data: dict) -> realize_module.Command:
    return realize_module.Command(
        skill=data["skill"],
        place=data.get("place"),
        places=tuple(data.get("places") or ()),
        distance_m=data.get("distance_m"),
        angle_deg=data.get("angle_deg"),
        direction=data.get("direction"),
        standoff_m=data.get("standoff_m"),
        magnitude=data.get("magnitude"),
        condition=data.get("condition"),
        target=data.get("target"),
        heading=data.get("heading"),
        repetitions=data.get("repetitions"),
        mods=tuple(data.get("mods") or ()),
    )


def build_perturbations(rows: list[dict], config) -> list[dict]:
    fraction = float(config["perturb_fraction"])
    rng = random.Random(f"perturb:{config['seed']}")
    eligible = [row for row in rows if row["source"] != "perturb"]
    rng.shuffle(eligible)
    selected = eligible[: int(len(eligible) * fraction)]
    levels = ("light", "moderate", "harsh")
    out: list[dict] = []
    for position, parent in enumerate(selected):
        level = levels[position % len(levels)]
        if parent["structure"].get("relation") == "conditional":
            continue
        clauses = parent.get("clauses") or []
        if clauses:
            degraded = [
                perturb.degrade(clause, int(config["seed"]) + position + index, level)
                for index, clause in enumerate(clauses)
            ]
            if not all(part.strip() for part in degraded):
                continue
            text = " ".join(degraded) if len(degraded) > 1 else degraded[0]
        else:
            text = perturb.degrade(parent["text"], int(config["seed"]) + position, level)
            if not text.strip():
                continue
            degraded = []
        row = dict(parent)
        row["text"] = text
        row["clauses"] = degraded
        row["source"] = "perturb"
        row["level"] = level
        row["family"] = f"{parent['family']}:perturb"
        out.append(row)
    return out


def finalize(
    rows: list[dict], spec, config, human_texts: set[str] | None = None
) -> tuple[list[dict], dict]:
    """Oráculo, deduplicado global y reporte."""
    seen: dict[str, str] = {}
    accepted: list[dict] = []
    rejects: Counter[str] = Counter()
    split_counts: Counter[str] = Counter()

    human_texts = human_texts or set()
    for row in rows:
        text_key = " ".join(normalize(row["text"]).split())
        prev_key = (
            " ".join(normalize(row["prev"]).split()) if row.get("prev") else None
        )
        if text_key in human_texts or (prev_key is not None and prev_key in human_texts):
            rejects["solapamiento-humano"] += 1
            continue
        structure = realize_module.Structure(
            intent=row["intent"],
            n_cmds=row["structure"]["n_cmds"],
            relation=row["structure"]["relation"],
            commands=tuple(_command_from_dict(item) for item in row["structure"]["commands"]),
        )
        if row["intent"] != "COMMAND":
            structure = realize_module.Structure(row["intent"], 0, None, ())
        errors = oracle.validate(
            spec, structure, row["intent"], row["text"], row.get("prev"), source=row["source"]
        )
        if errors:
            for error in errors:
                rejects[error.split(":")[0]] += 1
            continue
        # Sin turno anterior, la clave es el texto. Con turno anterior, el
        # contexto forma parte de la entrada: "y después al baño" tras "ve a la
        # cocina" y tras "anda al baño" son muestras distintas. El cruce de
        # texto se reporta aparte para no esconderlo.
        key = text_key
        if row.get("prev"):
            key = " ".join(normalize(row["prev"]).split()) + " | " + text_key
        if key in seen:
            rejects["duplicado"] += 1
            continue
        seen[key] = row["split"]
        split_counts[row["split"]] += 1
        row["id"] = f"{len(accepted):07d}"
        accepted.append(row)

    report = _report(accepted, spec, rejects, len(rows))
    return accepted, report


def _coverage(rows: list[dict]) -> dict:
    cells: dict[str, Counter] = {
        "skill_mod": Counter(),
        "skill_condition": Counter(),
        "skill_place": Counter(),
        "magnitude_skill": Counter(),
        "relation_n_cmds": Counter(),
        "rejection_reason": Counter(),
    }
    for row in rows:
        intent = row["intent"]
        if intent != "COMMAND":
            cells["rejection_reason"][intent] += 1
            continue
        commands = row["structure"]["commands"]
        if row["structure"]["n_cmds"] > 1:
            cells["relation_n_cmds"][f"{row['structure']['relation']}|{row['structure']['n_cmds']}"] += 1
        for command in commands:
            skill = command["skill"]
            for mod in command["mods"]:
                cells["skill_mod"][f"{skill}|{mod}"] += 1
            if command["condition"] not in (None, "none"):
                cells["skill_condition"][f"{skill}|{command['condition']}"] += 1
            if command["place"]:
                cells["skill_place"][f"{skill}|{command['place']}"] += 1
            if command["magnitude"]:
                cells["magnitude_skill"][f"{command['magnitude']}|{skill}"] += 1

    summary = {}
    for key, counter in cells.items():
        minimum = {
            "skill_mod": MINIMA["skill_mod"],
            "skill_condition": MINIMA["skill_condition"],
            "skill_place": MINIMA["skill_place"],
            "magnitude_skill": MINIMA["magnitude_skill"],
            "relation_n_cmds": MINIMA["relation_n_cmds"],
            "rejection_reason": MINIMA["rejection_reason"],
        }[key]
        below = {cell: count for cell, count in counter.items() if count < minimum}
        summary[key] = {
            "cells": len(counter),
            "minimum_required": minimum,
            "below_minimum": below,
            "min_count": min(counter.values()) if counter else 0,
            "pass": not below,
        }
    return summary


def _report(rows: list[dict], spec, rejects: Counter, attempted: int) -> dict:
    by_split = Counter(row["split"] for row in rows)
    by_source = Counter(row["source"] for row in rows)
    structures_by_split: dict[str, set[str]] = defaultdict(set)
    texts_by_split: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        structures_by_split[row["split"]].add(row["structure_id"])
        texts_by_split[row["split"]].add(" ".join(normalize(row["text"]).split()))

    split_sets: dict[str, set[str]] = defaultdict(set)
    noncommand_sets: dict[str, set[str]] = defaultdict(set)
    text_sets: dict[str, set[str]] = defaultdict(set)
    ellipsis_text_sets: dict[str, set[str]] = defaultdict(set)
    plain_text_sets: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row["intent"] == "COMMAND" and not any(
            command.get("place") == oracle.UNKNOWN_PLACE
            for command in row["structure"]["commands"]
        ):
            split_sets[row["structure_id"]].add(row["split"])
        else:
            noncommand_sets[row["structure_id"]].add(row["split"])
        clean_text = " ".join(normalize(row["text"]).split())
        text_sets[clean_text].add(row["split"])
        if row.get("prev"):
            ellipsis_text_sets[clean_text].add(row["split"])
        else:
            plain_text_sets[clean_text].add(row["split"])
    crossing = sum(1 for splits in split_sets.values() if len(splits) > 1)
    noncommand_crossing = sum(1 for splits in noncommand_sets.values() if len(splits) > 1)
    text_crossing = sum(1 for splits in text_sets.values() if len(splits) > 1)
    plain_text_crossing = sum(1 for splits in plain_text_sets.values() if len(splits) > 1)
    ellipsis_text_crossing = sum(
        1 for splits in ellipsis_text_sets.values() if len(splits) > 1
    )

    tiny_structures: set[str] = set()
    by_skill: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row["intent"] == "COMMAND":
            by_skill[row["structure"]["commands"][0]["skill"]].add(row["structure_id"])
    for structures in by_skill.values():
        if len(structures) <= 4:
            tiny_structures |= structures

    return {
        "rows": len(rows),
        "attempted": attempted,
        "oracle_rejection_rate": round(1 - len(rows) / attempted, 4) if attempted else 0.0,
        "oracle_rejects_by_filter": dict(rejects),
        "by_split": dict(by_split),
        "by_source": dict(by_source),
        "structures_total": len({row["structure_id"] for row in rows}),
        "structures_by_split": {key: len(value) for key, value in structures_by_split.items()},
        "texts_by_split": {key: len(value) for key, value in texts_by_split.items()},
        "structure_crossing_splits": crossing,
        "noncommand_structure_crossing": noncommand_crossing,
        "text_crossing_splits": text_crossing,
        "plain_text_crossing_splits": plain_text_crossing,
        "ellipsis_text_crossing_splits": ellipsis_text_crossing,
        "human_overlap_rows": rejects.get("solapamiento-humano", 0),
        "tiny_skill_structures": len(tiny_structures),
        "coverage": _coverage([row for row in rows if row["split"] == "train"]),
        "skills_in_train": dict(
            Counter(
                row["structure"]["commands"][0]["skill"]
                for row in rows
                if row["split"] == "train" and row["intent"] == "COMMAND"
            )
        ),
    }


def write_dataset(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def build(
    config: dict, human_path: Path | None = None
) -> tuple[list[dict], dict]:
    spec = spec_module.load()
    errors = spec_module.validate(spec)
    if errors:
        raise SystemExit("especificación inválida:\n" + "\n".join(errors))

    structures = realize_module.enumerate_structures(spec, int(config["max_mods"]))
    rows: list[dict] = []
    rows.extend(build_single(spec, structures, config))
    rows.extend(build_multi(spec, config))
    rows.extend(build_coordinated(spec, config))
    rows.extend(build_rejections(spec, config))
    rows.extend(build_ambiguous(spec, config))
    rows.extend(build_conditional(spec, config))
    rows.extend(build_values(spec, config))
    rows.extend(build_ellipsis(spec, rows, config))
    rows.extend(build_perturbations(rows, config))

    human_texts: set[str] = set()
    if human_path is not None and human_path.exists():
        for line in human_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                human_texts.add(" ".join(normalize(json.loads(line)["text"]).split()))
    return finalize(rows, spec, config, human_texts)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generador del corpus CORTEX")
    parser.add_argument("--config", type=Path, default=ROOT / "configs" / "corpus-lite.toml")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "generated" / "dataset-regen.jsonl")
    parser.add_argument("--report", type=Path, default=ROOT / "data" / "report-regen.json")
    parser.add_argument("--human", type=Path, default=ROOT / "data" / "human" / "test.jsonl")
    parser.add_argument("--strict", action="store_true", help="falla si una celda no llega al mínimo")
    args = parser.parse_args()

    config = dict(DEFAULT_CONFIG)
    if args.config.exists():
        config.update(tomllib.loads(args.config.read_text(encoding="utf-8")))

    rows, report = build(config, args.human)
    write_dataset(rows, args.out)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"filas aceptadas: {report['rows']:,} de {report['attempted']:,} intentos")
    print(f"  rechazo del oráculo: {report['oracle_rejection_rate']:.2%}")
    print(f"  particiones: {report['by_split']}")
    print(f"  fuentes:     {report['by_source']}")
    print(f"  estructuras: {report['structures_total']:,}")
    print(f"  cruzan partición: {report['structure_crossing_splits']} (habilidades chicas: {report['tiny_skill_structures']})")
    for name, cell in report["coverage"].items():
        status = "ok" if cell["pass"] else f"FALTA {cell['below_minimum']}"
        print(f"  cobertura {name:18s} {cell['cells']:3d} celdas, mínimo {cell['min_count']:4d} → {status}")

    if args.strict:
        failed = [name for name, cell in report["coverage"].items() if not cell["pass"]]
        if failed:
            raise SystemExit(f"cobertura incompleta: {failed}")


if __name__ == "__main__":
    main()
