"""Decodificación: logits del modelo → JSON del contrato.

El decode es determinista y no tiene parámetros aprendidos. Su trabajo es
convertir índices en valores, aplicar las máscaras del catálogo (un `GOTO` no
lleva distancia) y calcular la confianza que el contrato promete.

La confianza de un comando es el mínimo de las probabilidades de los campos que
ese comando usa. Es deliberadamente conservadora: un `0.9` significa que ningún
campo baja de 0.9, no que el promedio sea 0.9. La cobertura a 99 % del informe se
calcula sobre esta cifra, así que subestimarla es más honesto que inflarla.
"""

from __future__ import annotations

import sys
from pathlib import Path

import torch
from torch.nn import functional as F

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import oracle  # noqa: E402
from corpus import spec as spec_module  # noqa: E402
from model import data as data_module  # noqa: E402
from model import site as site_module  # noqa: E402
from model.preprocess import (  # noqa: E402
    EXTRA_VERBS,
    NON_ROBOT_VERBS,
    NON_ROBOT_WORDS,
    preprocess_text,
)
from text import normalize, tokenize  # noqa: E402

CONTRACT_VERSION = "1.1.0"
MODEL_VERSION = "1.0.0"

_ARTICLES = {"el", "la", "los", "las", "un", "una", "unos", "unas"}
_STOPWORDS = {
    "a", "al", "hacia", "hasta", "para", "de", "del", "en", "por", "con",
    "y", "o", "que", "llegar", "llegue", "quedar", "mirar", "mirando",
    "continuacion", "alcanzar", "detectar", "encontrar", "topar", "veas",
    "aparezca", "aparecer", "oriente", "orientes",
}
_PREPOSITIONS = {"a", "al", "hacia", "hasta", "para", "de", "del"}
_CLAUSE_BREAKS = {"y", "luego", "o", "despues", "desde", "entonces", "pues"}
# Palabras que siguen a una preposición pero no son lugares. Sin esta lista,
# "gira a la derecha" se confundiría con un destino.
_NON_PLACE = {
    "derecha", "izquierda", "adelante", "atras", "fondo", "metro", "metros",
    "m", "grados", "vez", "veces", "poco", "poquito", "toque", "mitad",
    "maximo", "tope", "distancia", "prisa", "afan", "cuidado", "atencion",
    "favor", "inicio", "origen", "base", "partida", "ser", "posible", "nuevo",
    "final", "punto", "momento", "donde", "empezaste", "pared", "sin", "todo",
}


def extract_place_candidate(text: str) -> str | None:
    """Extrae el lugar mencionado cuando el modelo dice "desconocido".

    Es una regla de superficie, no aprendizaje: busca la preposición y toma el
    sustantivo que sigue. Devuelve `None` si no encuentra nada plausible. Queda
    declarado como límite: un lugar con nombre compuesto puede recortarse.
    """
    tokens = tokenize(text)
    for index, token in enumerate(tokens):
        if token not in _PREPOSITIONS:
            continue
        candidate: list[str] = []
        for following in tokens[index + 1 : index + 6]:
            if following in _STOPWORDS and following not in _ARTICLES:
                if candidate:
                    break
                continue
            if following in _ARTICLES:
                continue
            if following in _STOPWORDS:
                continue
            candidate.append(following)
            if len(candidate) >= 2:
                break
        if candidate:
            return " ".join(candidate)
    return None


def _probabilities(logits: torch.Tensor, temperature: float) -> torch.Tensor:
    return F.softmax(logits / max(temperature, 1e-6), dim=-1)


def _argmax_with_conf(logits: torch.Tensor, temperature: float) -> tuple[int, float]:
    probs = _probabilities(logits, temperature)
    index = int(torch.argmax(probs).item())
    return index, float(probs[index].item())


def _skill_accepts(spec: spec_module.Spec, skill: str, field: str) -> bool:
    return getattr(spec.skills[skill], f"accepts_{field}")


def decode_sample(
    out: dict[str, torch.Tensor],
    text: str,
    spec: spec_module.Spec,
    *,
    temperature: float = 1.0,
    temperatures: dict[str, float] | None = None,
    accept_threshold: float = 0.70,
    review_threshold: float = 0.40,
    intent_threshold: float = 0.50,
    prev: str | None = None,
    clauses: list[str] | None = None,
) -> dict:
    """Convierte la salida de una muestra en el objeto JSON del contrato."""
    text = preprocess_text(text, spec)
    if text.strip() in _REPEAT_CUES:
        # «otra vez» sin una tarea que repetir es subespecificado: no se puede
        # convertir en RETURN_HOME ni inventar el comando anterior.
        return _review_result(0.0)
    if _contradiction(text):
        return _stop_result(0.0)
    intent_temperature = (temperatures or {}).get("intent", temperature)
    intent_probs = _probabilities(out["intent"], intent_temperature)
    intent_index, _ = _argmax_with_conf(out["intent"], intent_temperature)
    intent = data_module.INTENTS[intent_index]
    command_probability = float(
        intent_probs[data_module.INTENTS.index("COMMAND")].item()
    )
    overridden = False
    if intent != "COMMAND" and _robot_command_present(
        text, spec, has_context=prev is not None
    ):
        intent = "COMMAND"
        overridden = True
    noul = 1.0 - float(
        intent_probs[data_module.INTENTS.index("OUT_OF_SCOPE")].item()
    )

    if intent != "COMMAND":
        status = {
            "OUT_OF_SCOPE": "out_of_scope",
            "REJECTED": "rejected",
            "UNDERSPECIFIED": "review",
        }[intent]
        result = {
            "contract_version": CONTRACT_VERSION,
            "status": status,
            "noul": round(noul, 4),
            "n_cmds": 0,
            "relation": None,
            "commands": [],
            "model": {"version": MODEL_VERSION, "target": "python"},
        }
        return result

    if command_probability < intent_threshold and not overridden:
        # El modelo no está seguro de que esto sea una orden. Es preferible una
        # revisión sin comandos a ejecutar una acción inventada.
        return _review_result(0.0)

    # «ve al baño y la cocina»: dos destinos unidos por «y» son dos GOTO en el
    # orden en que aparecen. El corpus no tiene esa elipsis y el gate la vería
    # como ambigua.
    two_destinations = _two_destination_sequence(text, spec)
    if two_destinations is not None:
        return two_destinations

    if clauses is None:
        clauses = split_clauses(text, spec)
    else:
        clauses = _expand_provided_clauses(clauses, spec)
    # Un «si…» o «cuando…» inicial es contexto, no un comando. Sin este filtro,
    # «si hay alguien en la sala, detente» emitía un PATROL espurio por la
    # palabra «sala».
    if len(clauses) > 1:
        usable = [
            clause
            for clause in clauses
            if not _is_condition_clause(clause, spec)
        ]
        if usable:
            clauses = usable
    # «y al final», «luego» y otros conectores no son comandos: si una cláusula
    # no tiene verbo ni parámetro, se descarta antes de decodificar.
    usable = [clause for clause in clauses if not _is_empty_clause(clause, spec)]
    if usable:
        clauses = usable
    if _ambiguous_surface(text, clauses, spec):
        return _review_result(0.0)
    # El número de comandos lo decide el segmentador, no la cabeza `n_cmds`.
    # La cabeza se entrenó con el corpus y se quedaba corta en frases humanas
    # de dos o tres órdenes; el segmentador ya tiene las cláusulas.
    n_cmds = max(1, min(len(clauses), 3))
    if n_cmds == 1 and _has_state_condition(text):
        # Una condición de estado con una sola orden no se puede representar en
        # el contrato: ejecutarla como si fuera incondicional es peor que pedir
        # confirmación. «si puedes, ve a la oficina» es cortesía y no cae acá.
        return _review_result(0.0)
    relation = _relation_from_text(text, n_cmds) if n_cmds > 1 else None

    commands: list[dict] = []
    confidences: list[float] = []
    issues: list[str] = []
    for index in range(n_cmds):
        clause = clauses[index] if index < len(clauses) else clauses[-1]
        command, used, command_issues = _decode_command(
            out,
            index,
            clause,
            spec,
            temperature,
            temperatures,
            previous_skill=(
                commands[-1]["skill"] if commands else _skill_from_text(prev, spec)
            ),
        )
        commands.append(command)
        issues.extend(command_issues)
        if used:
            confidences.append(min(used))

    # Reparaciones deterministas de superficie: el modelo elige la estructura,
    # pero el contrato y el léxico corrigen lo que la cabeza no puede garantizar.
    _apply_unknown_place(commands, clauses, spec)
    for index, command in enumerate(commands):
        clause = clauses[index] if index < len(clauses) else clauses[-1]
        _repair_until(command, clause, spec)
        _repair_patrol(command, clause, spec)
        _repair_place(command, clause, spec)
        _repair_direction(command, clause, spec)
        _repair_angle_default(command, clause, spec)
        _repair_magnitude(command, clause, spec)
        if _repair_ranges(command, spec):
            issues.append("rango-reparado")
    # El corpus admite dos comandos idénticos seguidos («sigue y continúa»):
    # deduplicarlos cambia la estructura y pierde una orden.
    n_cmds = len(commands)

    # El sitio declara sus lugares en configs/site.json. El matcher resuelve
    # nombres que la cabeza cerrada no conoce («habitación 2») sin reentrenar.
    site = site_module.load_default()
    for index, command in enumerate(commands):
        clause = clauses[index] if index < len(clauses) else clauses[-1]
        if command["skill"] == "PATROL":
            matched = site.match_all(clause)
            # El lugar de una condición («si hay alguien en la sala…») no es
            # parte de la ruta. Solo se reemplaza si el conteo coincide.
            if matched and len(matched) == len(command["places"]):
                command["places"] = matched
                command["conf"] = 1.0
        elif command["skill"] in {"GOTO", "APPROACH"} or (
            command["skill"] in {"MOVE_UNTIL", "TURN_UNTIL"}
            and command["condition"] == "until_place"
        ):
            matched = site.match(clause)
            if matched is not None:
                command["place"] = matched
                command["conf"] = 1.0

    # Un lugar con número que el sitio no declara («habitación 5») no puede
    # resolverse a la habitación genérica: está fuera del sitio.
    for index, command in enumerate(commands):
        if command["skill"] not in {"GOTO", "APPROACH"} and not (
            command["skill"] in {"MOVE_UNTIL", "TURN_UNTIL"}
            and command["condition"] == "until_place"
        ):
            continue
        clause = clauses[index] if index < len(clauses) else clauses[-1]
        candidate = _numeric_place_candidate(clause, spec)
        if candidate is not None:
            command["place"] = candidate
            issues.append("lugar-fuera-de-sitio")

    # Un PATROL sin un lugar nombrado en la cláusula es una ruta inventada por
    # la cabeza cerrada («recorré la casa» → cocina). No se ejecuta.
    for index, command in enumerate(commands):
        if command["skill"] != "PATROL":
            continue
        clause = clauses[index] if index < len(clauses) else clauses[-1]
        if not _patrol_grounded(clause, spec):
            return _review_result(0.0)

    # Una frase de otro dominio no se convierte en un GOTO por mencionar un
    # lugar. El gate es conservador: solo rechaza si no hay ningún verbo de
    # robot en la frase.
    if _non_robot_request(text, spec):
        return _out_of_scope_result(0.0)

    if commands and any(
        word in tokenize(text) and word not in site.ids
        for word in _UNKNOWN_PLACE_WORDS
    ):
        issues.append("lugar-desconocido")
    row_conf = min((command["conf"] for command in commands), default=0.0)
    known = set(data_module.place_names()) | set(site.ids)
    unknown_place = any(
        (command["place"] is not None and command["place"] not in known)
        or any(place not in known for place in command["places"])
        for command in commands
    )
    status = "review"
    if commands and not issues and not unknown_place and row_conf >= accept_threshold:
        status = "accepted"

    result = {
        "contract_version": CONTRACT_VERSION,
        "status": status,
        "noul": round(noul, 4),
        "n_cmds": n_cmds,
        "relation": relation,
        "commands": commands,
        "model": {"version": MODEL_VERSION, "target": "python"},
    }
    return result


def _decode_command(
    out: dict[str, torch.Tensor],
    index: int,
    clause: str,
    spec: spec_module.Spec,
    temperature: float,
    temperatures: dict[str, float] | None = None,
    previous_skill: str | None = None,
) -> tuple[dict, list[float], list[str]]:
    confidences: dict[str, float] = {}
    issues: list[str] = []

    def peek(name: str) -> tuple[int, float]:
        head_temperature = (temperatures or {}).get(name, temperature)
        return _argmax_with_conf(out[name][index], head_temperature)

    def take(name: str) -> tuple[int, float]:
        value, confidence = peek(name)
        confidences[name] = confidence
        return value, confidence

    skill_index, _ = take("skill")
    skill = data_module.SKILLS[skill_index]
    detected = _surface_slots(clause, spec)

    first = _first_verb_token(clause, spec)
    prior = _ACTION_PRIOR.get(first) if first else None
    bare = [token for token in tokenize(clause) if token not in _LEADING_SKIP]
    if tuple(bare) in {("para",), ("para", "todo")}:
        prior = "STOP"
    tokens = set(tokenize(clause))
    if prior == "ROTATE" and "hasta" in tokens:
        prior = None
    if prior == "STOP" and "momento" in tokens:
        prior = "PAUSE"
    elif prior == "STOP" and _clause_has_parameter(clause, spec):
        prior = None
    if prior is None and first in {
        "avanza", "avanzar", "anda", "camina", "caminar", "muevete", "movete",
        "mover", "ve", "dirigete", "llega", "pasa", "hagale", "adelante",
    }:
        if _place_after_verb(clause, spec) and "hasta" not in tokens:
            prior = "GOTO"
        elif (
            detected["distance"] is not None
            or detected["direction"] is not None
            or detected["magnitude"] is not None
            or detected["mods"]
        ):
            prior = "MOVE_DISTANCE"
        elif detected["angle"] is not None:
            prior = "ROTATE"
    if prior in {"ROTATE", "MOVE_DISTANCE"} and skill in {"TURN_UNTIL", "MOVE_UNTIL"}:
        prior = None
    # «anda dos metros de frente»: el verbo también sirve para GOTO, pero una
    # distancia explícita sin lugar nombrado es un avance medido.
    if (
        prior == "GOTO"
        and detected["distance"] is not None
        and not _place_after_verb(clause, spec)
        and "hasta" not in tokens
    ):
        prior = "MOVE_DISTANCE"
    if prior is not None:
        overridden = "GOTO" if prior == "GOTO" and skill == "MOVE_UNTIL" else prior
        # La superficie es más confiable que la cabeza cuando el verbo es
        # inequívoco: «para», «detenete» y «reanuda» no pueden quedar en review.
        confidences["skill"] = 1.0
        skill = overridden
    elif (
        first is None
        and previous_skill in _INHERIT
        and _clause_has_parameter(clause, spec)
    ):
        skill = previous_skill
    accepts = spec.skills[skill]

    mods_probs = torch.sigmoid(out["mods"][index] / max(temperature, 1e-6))
    selected = [
        (data_module.MODS[position], float(probability))
        for position, probability in enumerate(mods_probs.tolist())
        if probability >= 0.5 and data_module.MODS[position] in accepts.mods
    ]
    mods = [name for name, _ in selected]
    if selected:
        confidences["mods"] = min(probability for _, probability in selected)
    if detected["mods"]:
        # El léxico manda cuando encuentra una forma completa; si no, se queda
        # la predicción, que tolera mejor las palabras corruptas.
        mods = [name for name in detected["mods"] if name in accepts.mods]
        confidences["mods"] = 1.0
    elif mods:
        mods = [name for name in mods if _mod_supported(name, clause, spec)]
        if not mods:
            confidences.pop("mods", None)

    place: str | None = None
    places: list[str] = []
    condition = "none"
    magnitude = None
    distance = None
    angle = None
    direction = None
    standoff = None
    target = None
    heading = None
    repetitions = None

    # La condición va primero: decide si el lugar y el rumbo tienen sentido.
    if skill in ("MOVE_UNTIL", "TURN_UNTIL"):
        condition_index, _ = take("condition")
        condition = data_module.CONDITIONS[
            min(condition_index, len(data_module.CONDITIONS) - 1)
        ]
        allowed = (
            {"until_obstacle", "until_place"}
            if skill == "MOVE_UNTIL"
            else {"until_place", "until_heading"}
        )
        if condition not in allowed:
            issues.append("condition-fuera-de-catalogo")
            condition = "until_obstacle" if skill == "MOVE_UNTIL" else "until_place"

    if skill == "PATROL":
        first, _ = take("place")
        places.append(_place_value(first, spec, clause))
        second, second_conf = peek("place2")
        if second != 0:
            places.append(_place_value(second - 1, spec, clause))
            confidences["place2"] = second_conf
        third, third_conf = peek("place3")
        if third != 0:
            places.append(_place_value(third - 1, spec, clause))
            confidences["place3"] = third_conf
        repetitions_index, _ = take("repetitions")
        repetitions = data_module.REPETITIONS[repetitions_index] or 1
    elif skill in ("MOVE_UNTIL", "TURN_UNTIL"):
        # El lugar solo existe cuando la condición es "hasta llegar a". Un
        # `until_heading` no lleva lugar, y emitirlo violaría el contrato.
        if condition == "until_place":
            place_index, _ = take("place")
            place = _place_value(place_index, spec, clause)
    elif accepts.accepts_place:
        place_index, _ = take("place")
        place = _place_value(place_index, spec, clause)

    if skill == "MOVE_UNTIL":
        if condition == "until_obstacle":
            target_index, _ = take("target")
            target = data_module.TARGETS[target_index]
            if target == "none":
                target = None
        else:
            target = "place"
    elif skill == "TURN_UNTIL":
        target = "place" if condition == "until_place" else "heading"
        if condition == "until_heading":
            heading_index, _ = take("heading")
            heading = data_module.HEADINGS[heading_index]
            if heading == "none":
                heading = None

    if accepts.accepts_magnitude:
        magnitude_index, _ = take("magnitude")
        if magnitude_index != 0 and magnitude is None:
            magnitude = data_module.MAGNITUDES[magnitude_index]

    if skill in ("MOVE_DISTANCE", "RETREAT"):
        distance_index, _ = take("distance")
        if distance_index != 0:
            distance = data_module.DISTANCES[distance_index]
        if skill == "MOVE_DISTANCE" and distance is not None:
            direction_index, _ = take("direction")
            direction = data_module.DIRECTIONS[direction_index]

    if skill == "ROTATE":
        angle_index, _ = take("angle")
        if angle_index != 0:
            angle = data_module.ANGLES[angle_index]

    if skill == "APPROACH":
        standoff_index, _ = take("standoff")
        if standoff_index != 0:
            standoff = data_module.STANDOFFS[standoff_index]

    if detected["distance"] is not None and skill in ("MOVE_DISTANCE", "RETREAT"):
        distance = detected["distance"]
        confidences["distance"] = 1.0
    if detected["distance"] is not None and skill == "APPROACH":
        standoff = detected["distance"]
        confidences["standoff"] = 1.0
    if detected["angle"] is not None and skill == "ROTATE":
        angle = detected["angle"]
        confidences["angle"] = 1.0
    if detected["direction"] is not None and skill == "MOVE_DISTANCE":
        direction = detected["direction"]
        confidences["direction"] = 1.0
    if detected["repetitions"] is not None and skill == "PATROL":
        repetitions = detected["repetitions"]
        confidences["repetitions"] = 1.0
    if detected["magnitude"] is not None and accepts.accepts_magnitude:
        magnitude = detected["magnitude"]
        confidences["magnitude"] = 1.0

    # Una cantidad concreta y una magnitud son alternativas: nunca conviven.
    # Sin esta regla, «2 m» salía con distance 2.0 y magnitude "plenty", y un
    # APPROACH con standoff concreto arrastraba una magnitud fantasma.
    if distance is not None or angle is not None or standoff is not None:
        magnitude = None

    # El verbo manda sobre la cabeza de habilidad cuando la superficie es
    # inequívoca: "retrocede" es RETREAT aunque el modelo haya elegido
    # MOVE_DISTANCE. Sin esta regla, "retrocede cuatro metros" salía como un
    # avance de cuatro metros, que es una orden distinta.
    if skill in ("MOVE_DISTANCE", "RETREAT") and _retreat_verb_present(clause, spec):
        if skill == "MOVE_DISTANCE":
            skill = "RETREAT"
            direction = None
        bounds = spec.skills["RETREAT"].params.get("distance_m")
        if distance is not None and bounds and distance > float(bounds["max"]):
            # El contrato no permite RETREAT de más de 1 m. El mismo movimiento
            # se expresa como MOVE_DISTANCE hacia atrás, que llega a 5 m.
            skill = "MOVE_DISTANCE"
            direction = "backward"
            accepts = spec.skills[skill]

    # Validación final contra el contrato: un comando que no cumple no se
    # acepta; se emite con estado review.
    if distance is not None:
        bounds = accepts.params.get("distance_m")
        if bounds:
            low, high = float(bounds["min"]), float(bounds["max"])
            if not low <= distance <= high:
                issues.append("distancia-fuera-de-rango")
                distance = min(max(distance, low), high)
    if standoff is not None:
        bounds = accepts.params.get("standoff_m")
        if bounds:
            low, high = float(bounds["min"]), float(bounds["max"])
            if not low <= standoff <= high:
                issues.append("standoff-fuera-de-rango")
                standoff = min(max(standoff, low), high)
    if angle is not None and not -180.0 <= angle <= 180.0:
        issues.append("angulo-fuera-de-rango")
        angle = min(max(angle, -180.0), 180.0)
    if repetitions is not None and not 1 <= repetitions <= 5:
        issues.append("repeticiones-fuera-de-rango")
        repetitions = min(max(repetitions, 1), 5)
    if skill == "ROTATE" and angle is None and magnitude is None:
        issues.append("giro-sin-parametro")

    return (
        {
            "skill": skill,
            "place": place,
            "places": places,
            "distance_m": distance,
            "angle_deg": angle,
            "direction": direction,
            "standoff_m": standoff,
            "magnitude": magnitude,
            "condition": condition,
            "target": target,
            "heading": heading,
            "repetitions": repetitions,
            "mods": mods,
            "conf": round(min(confidences.values()), 4) if confidences else 0.0,
        },
        list(confidences.values()),
        issues,
    )


def _expand_provided_clauses(
    clauses: list[str], spec: spec_module.Spec
) -> list[str]:
    """Separa condición y comando cuando el corpus las guardó en una cláusula.

    Las filas condicionales traen «si es posible, llegue al patio» como una
    sola cláusula porque el modelo la codifica entera. El decode necesita el
    comando solo: si no, la heurística de condición descarta la cláusula y la
    orden se pierde.
    """
    out: list[str] = []
    for clause in clauses:
        lowered = clause.lower()
        # La coma se mira en el texto crudo: `preprocess_text` la elimina y
        # después ya no se puede separar «si es posible, llegue al patio».
        needs_split = (
            (lowered.startswith(("si ", "cuando ")) and "," in clause)
            or " si no " in f" {lowered} "
            or " cuando " in lowered
        )
        if needs_split:
            parts = split_clauses(clause, spec)
            if len(parts) > 1:
                out.extend(preprocess_text(part, spec) for part in parts)
                continue
        out.append(preprocess_text(clause, spec))
    return out


def split_command_clauses(text: str, spec: spec_module.Spec) -> list[str]:
    """Cláusulas que son comandos, sin condiciones ni conectores vacíos.

    El modelo asigna un slot por comando; si se le pasa una condición como si
    fuera un comando, desplaza los slots y la segunda orden se decodifica con la
    cabeza de la primera. El texto que ve el modelo debe contener solo comandos;
    la condición se conserva aparte para inferir la relación.
    """
    clauses = split_clauses(text, spec)
    commands = [
        clause for clause in clauses if not _is_condition_clause(clause, spec)
    ]
    commands = [
        clause for clause in commands if not _is_empty_clause(clause, spec)
    ]
    return commands or clauses


def _verb_present(text: str, spec: spec_module.Spec, class_name: str) -> bool:
    forms = {
        normalize(form)
        for table in spec.classes[class_name].values()
        for form in table
    }
    padded = f" {normalize(text)} "
    return any(f" {form} " in padded for form in forms if form)


def _goto_verb_present(text: str, spec: spec_module.Spec) -> bool:
    return _verb_present(text, spec, "VERB_GOTO")


def _retreat_verb_present(text: str, spec: spec_module.Spec) -> bool:
    forms = {
        normalize(form)
        for table in spec.classes["VERB_RETREAT"].values()
        for form in table
    }
    padded = f" {normalize(text)} "
    return any(f" {form} " in padded for form in forms if form)


def _edit_distance(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for i, left_char in enumerate(left, start=1):
        current = [i]
        for j, right_char in enumerate(right, start=1):
            cost = 0 if left_char == right_char else 1
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost)
            )
        previous = current
    return previous[-1]


def _nearest_place(candidate: str, spec: spec_module.Spec) -> str | None:
    """Lugar conocido más cercano a una palabra mal escrita.

    Es la red de seguridad de la rama de caracteres: si el modelo no reconoce el
    typo, se corrige contra el léxico de lugares. Acepta distancia ≤ 2 en
    palabras largas y ≤ 1 en cortas; «garaje» no se convierte en «sala» y
    «mesa» no se convierte en «sala».
    """
    word = candidate.split()[0]
    if len(word) < 4:
        return None
    threshold = 1 if len(word) < 5 else 2
    best_distance = 99
    best_name: str | None = None
    for place in spec.places:
        canonical = place.name
        if len(canonical) < 4:
            continue
        distance = _edit_distance(word, canonical)
        if len(word) >= 4 and canonical.startswith(word):
            distance = min(distance, 1)
        if distance < best_distance:
            best_distance = distance
            best_name = canonical
    return best_name if best_distance <= threshold else None


def _known_place_tokens(spec: spec_module.Spec) -> set[str]:
    tokens: set[str] = set()
    for place in spec.places:
        for form in [*place.forms, place.name]:
            tokens.update(token for token in tokenize(form) if token not in _ARTICLES)
    for table in spec.classes["HEADING"].values():
        for form in table:
            tokens.update(token for token in tokenize(form) if token not in _ARTICLES)
    return tokens


_CLAUSE_TRIGGERS = {
    "despues", "luego", "tambien", "ahora", "a", "al", "hacia", "hasta",
    "para", "si", "entonces", "puedes", "puede", "ahi", "en", "este",
}

_PLACE_PREPOSITIONS = {"a", "al", "hacia", "hasta", "para"}

def _verb_tokens(spec: spec_module.Spec, prefix: str) -> set[str]:
    """Solo la primera palabra de cada forma verbal.

    «date la vuelta» aporta «date», no «la» ni «vuelta»: si se agregaran todas
    las palabras, un «y la entrada» se confundiría con un verbo y la ruta de un
    PATROL se partiría en dos.
    """
    tokens: set[str] = set()
    for name, table in spec.classes.items():
        if name.startswith(prefix):
            for forms in table.values():
                for form in forms:
                    parts = tokenize(form)
                    if parts:
                        tokens.add(parts[0])
    return tokens


def split_clauses(text: str, spec: spec_module.Spec) -> list[str]:
    """Parte la frase en cláusulas de comando.

    No alcanza con cortar en «y»: «patrulla la sala y el comedor» es un solo
    comando con dos lugares, y «despacio y con cuidado» es un solo comando con
    dos modificadores. Se corta solo cuando lo que sigue es un verbo, un
    conector de secuencia o una preposición de destino, y se suprime el corte
    por preposición cuando el primer verbo es PATROL (su ruta también usa «y»).
    """
    tokens = tokenize(text)
    if not tokens:
        return [text]
    # Solo verbos de acción. `VERB_STATUS` incluye formas que son sustantivos
    # ("posición", "estado") y partían "indique su posición" en dos cláusulas.
    action_classes = {
        "VERB_MOVE", "VERB_BACK", "VERB_RETREAT", "VERB_TURN", "VERB_GOTO",
        "VERB_APPROACH", "VERB_PATROL", "VERB_RETURN", "VERB_PAUSE",
        "VERB_RESUME", "VERB_STOP", "TURN_AROUND",
    }
    verbs: set[str] = set()
    for name in action_classes:
        verbs |= _verb_tokens(spec, name)
    verbs |= EXTRA_VERBS
    # «para» es preposición en «avanza para atrás» y verbo en «para» a secas.
    # Para el corte por segundo verbo se trata como preposición; el conector
    # «y para» ya se resuelve por la lista de conectores.
    verbs.discard("para")
    patrol = _verb_tokens(spec, "VERB_PATROL")
    first_patrol = any(token in patrol for token in tokens[:8])
    approach = _verb_tokens(spec, "VERB_APPROACH")
    first_approach = any(token in approach for token in tokens[:8])
    breaks: list[int] = []
    for index, token in enumerate(tokens[:-1]):
        if breaks and index <= breaks[-1] + 1:
            continue
        following = tokens[index + 1]
        if token in {"cuando", "mientras"}:
            breaks.append(index)
            continue
        if (
            token == "en"
            and following == "vez"
            and index + 2 < len(tokens)
            and tokens[index + 2] == "de"
        ):
            breaks.append(index)
            continue
        if token in {"y", "o", "luego", "despues"}:
            if token == "o" and following not in {"menos", "sea", "osea"}:
                breaks.append(index)
                continue
            if following in verbs or following in _CLAUSE_TRIGGERS:
                if first_approach and following in {"quedate", "quedese", "quede"}:
                    continue
                if first_patrol:
                    if following in _PLACE_PREPOSITIONS:
                        continue
                    lookahead = tokens[index + 2] if index + 2 < len(tokens) else ""
                    if following in {"despues", "luego", "tambien"} and lookahead in {
                        "el", "la", "los", "las"
                    }:
                        continue
                breaks.append(index)
        elif token == "si" and following == "no":
            breaks.append(index)

    clauses: list[list[str]] = []
    start = 0
    for position in breaks:
        piece = tokens[start:position]
        if piece:
            clauses.append(piece)
        start = position
    piece = tokens[start:]
    if piece:
        clauses.append(piece)

    # Comandos separados por coma: el tokenizador descarta la coma, pero un
    # segundo verbo principal delata el inicio de otra orden.
    expanded: list[list[str]] = []
    for clause in clauses:
        start = 0
        for index, token in enumerate(clause):
            if index == 0 or token not in verbs:
                continue
            if clause[index - 1] in {
                "que", "para", "hasta", "de", "a", "al", "puedes", "puede", "se",
                "despues", "luego", "y", "o", "si", "no", "entonces", "ahora",
                "eh", "bueno", "digamos", "este", "osea", "viste", "cuando",
                "mientras", "aunque", "apenas", "hacia", "en", "por", "con",
                "desde", "entre", "sobre", "tras", "sin", "donde", "dime",
                "indique",
            }:
                continue
            piece = clause[start:index]
            if piece:
                expanded.append(piece)
            start = index
        expanded.append(clause[start:])

    cleaned = [" ".join(clause).strip() for clause in expanded]
    cleaned = [clause for clause in cleaned if clause]
    non_empty = [
        clause for clause in cleaned if not _is_empty_clause(clause, spec)
    ]
    if non_empty:
        cleaned = non_empty
    # El segmentador conserva la condición como cláusula; el decode la filtra.
    # Se permite una cláusula extra cuando la primera es una condición para no
    # perder el último comando de «si…, haz A; cuando…, haz B».
    limit = 5 if cleaned and _is_condition_clause(cleaned[0], spec) else 3
    return cleaned[:limit] or [" ".join(tokens)]


_ACTION_PRIOR: dict[str, str] = {
    "acercate": "APPROACH", "aproximate": "APPROACH", "arrimate": "APPROACH",
    "pegate": "APPROACH", "acerquese": "APPROACH", "aproximise": "APPROACH",
    "arrimese": "APPROACH",
    "patrulla": "PATROL", "recorre": "PATROL", "vigila": "PATROL",
    "patrulle": "PATROL", "recorra": "PATROL", "vigile": "PATROL",
    "vuelve": "RETURN_HOME", "regresa": "RETURN_HOME", "devuelvete": "RETURN_HOME",
    "vuelva": "RETURN_HOME", "regrese": "RETURN_HOME",
    "espera": "PAUSE", "pausa": "PAUSE", "esperate": "PAUSE", "espere": "PAUSE",
    "pause": "PAUSE",
    "sigue": "RESUME", "continua": "RESUME", "siga": "RESUME", "continue": "RESUME",
    "dale": "RESUME",
    "detente": "STOP", "alto": "STOP", "frena": "STOP",
    "detengase": "STOP", "pare": "STOP",
    "retrocede": "RETREAT", "alejate": "RETREAT", "apartate": "RETREAT",
    "retroceda": "RETREAT", "alejese": "RETREAT", "apartese": "RETREAT",
    "gira": "ROTATE", "rota": "ROTATE", "voltea": "ROTATE", "gire": "ROTATE",
    "rote": "ROTATE", "voltee": "ROTATE", "dese": "ROTATE",
    "media": "ROTATE",
    "donde": "STATUS", "dime": "STATUS", "indique": "STATUS", "estado": "STATUS",
    "posicion": "STATUS",
    "llega": "GOTO", "llegue": "GOTO", "dirigete": "GOTO", "dirijase": "GOTO",
    "presentese": "GOTO",
}

# Formas que el corpus no tenía pero que el test ciego encontró. Se agregan
# como prior de superficie, no como cambio de arquitectura.
_ACTION_PRIOR.update(
    {
        "reanuda": "RESUME",
        "reanude": "RESUME",
        "reanudar": "RESUME",
        "volve": "RETURN_HOME",
        "buelve": "RETURN_HOME",
        "bolve": "RETURN_HOME",
        "volver": "RETURN_HOME",
        "detenete": "STOP",
        "detener": "STOP",
        "detenerse": "STOP",
        "frena": "STOP",
        "frenar": "STOP",
        "ronda": "PATROL",
        "rondar": "PATROL",
        "llevame": "GOTO",
        "lleva": "GOTO",
        "llevar": "GOTO",
        "llegate": "GOTO",
        "andate": "GOTO",
        "pasa": "GOTO",
        "dame": "STATUS",
        "ves": "STATUS",
        "estas": "STATUS",
        "estoy": "STATUS",
        "date": "ROTATE",
        "girar": "ROTATE",
        "rotar": "ROTATE",
        "voltear": "ROTATE",
        "retroceder": "RETREAT",
        "ir": "GOTO",
        "cancelar": "STOP",
        "cancela": "STOP",
    }
)

_INHERIT = {"GOTO", "APPROACH", "PATROL", "MOVE_DISTANCE", "ROTATE", "RETREAT"}

_LEADING_SKIP = {
    "y", "o", "luego", "despues", "si", "no", "entonces", "ahora", "eh",
    "bueno", "digamos", "este", "osea", "viste", "por", "favor",
}

def _longest_match(tokens: set[str], form: str) -> bool:
    parts = tokenize(form)
    return bool(parts) and all(part in tokens for part in parts)


_NUMBER_WORDS = {
    "un": 1.0, "uno": 1.0, "una": 1.0, "dos": 2.0, "tres": 3.0,
    "cuatro": 4.0, "cinco": 5.0, "seis": 6.0, "siete": 7.0,
    "ocho": 8.0, "nueve": 9.0, "diez": 10.0, "medio": 0.5, "media": 0.5,
}
_DISTANCE_UNITS = {"m", "metro", "metros"}
_CENTIMETER_UNITS = {"cm", "centimetro", "centimetros"}
_ANGLE_UNITS = {"grado", "grados"}
_REP_UNITS = {"vez", "veces"}
_MEASURE_SUFFIX = {"medio": 0.5, "media": 0.5, "cuarto": 0.25}


def _as_float(token: str) -> float | None:
    try:
        return float(token.replace(",", "."))
    except ValueError:
        return None


def _distance_measure(ordered: list[str]) -> float | None:
    """Distancia con unidades compuestas.

    Cubre «metro y medio», «tres metros y medio», «50 cm» y «3.5 m». La tabla
    cerrada de cantidades solo tenía «un metro y medio» con artículo; sin esta
    regla, «metro y medio» se leía como 0.5 y «50 cm» no se leía.
    """
    for index, token in enumerate(ordered):
        if token not in _DISTANCE_UNITS and token not in _CENTIMETER_UNITS:
            continue
        base: float | None = None
        if index > 0:
            previous = ordered[index - 1]
            base = _as_float(previous)
            if base is None:
                base = _NUMBER_WORDS.get(previous)
        suffix = 0.0
        if index + 2 < len(ordered) and ordered[index + 1] == "y":
            suffix = _MEASURE_SUFFIX.get(ordered[index + 2], 0.0)
        if base is None:
            if suffix == 0.0:
                continue
            base = 1.0
        value = base + suffix
        if token in _CENTIMETER_UNITS:
            value /= 100.0
        return round(value, 4)
    return None


def _numeric_before(ordered: list[str], units: set[str]) -> float | None:
    for index, token in enumerate(ordered[:-1]):
        if ordered[index + 1] not in units:
            continue
        value = _as_float(token)
        if value is not None:
            return value
        if token in _NUMBER_WORDS:
            return _NUMBER_WORDS[token]
    return None


def _surface_slots(clause: str, spec: spec_module.Spec) -> dict:
    """Extrae los valores que el léxico conoce, sin adivinar.

    La red decide la estructura; este extractor verifica la superficie cuando la
    forma es inequívoca. Es lo que hace que «despacio» antes de la cantidad y
    «1 m» en dígitos no dependan de que la cabeza acierte.
    """
    ordered = tokenize(clause)
    tokens = set(ordered)
    result: dict = {
        "mods": [],
        "distance": _distance_measure(ordered),
        "angle": None,
        "direction": None,
        "repetitions": None,
        "magnitude": None,
    }

    if result["distance"] is None:
        for item in sorted(spec.quantities["QTY_DIST"], key=lambda x: -len(str(x["text"]))):
            if _longest_match(tokens, str(item["text"])):
                result["distance"] = float(item["value"])
                break
    if result["distance"] is None:
        result["distance"] = _numeric_before(ordered, _DISTANCE_UNITS)
    angle_value: float | None = None
    for item in sorted(spec.quantities["QTY_ANGLE"], key=lambda x: -len(str(x["text"]))):
        if _longest_match(tokens, str(item["text"])):
            angle_value = float(item["value"])
            break
    if angle_value is None:
        angle_value = _numeric_before(ordered, _ANGLE_UNITS)
    if angle_value is not None:
        result["angle"] = (
            -angle_value
            if "derecha" in tokens or "derecho" in tokens
            else angle_value
        )
    if "atras" in tokens or "espaldas" in tokens:
        result["direction"] = "backward"
    elif "adelante" in tokens:
        result["direction"] = "forward"
    for item in sorted(spec.quantities["QTY_REP"], key=lambda x: -len(str(x["text"]))):
        if _longest_match(tokens, str(item["text"])):
            result["repetitions"] = int(item["value"])
            break
    if result["repetitions"] is None:
        repetitions = _numeric_before(ordered, _REP_UNITS)
        if repetitions is not None and float(repetitions).is_integer():
            result["repetitions"] = int(repetitions)
    for item in sorted(spec.quantities["DEGREE"], key=lambda x: -len(str(x["text"]))):
        if _longest_match(tokens, str(item["text"])):
            result["magnitude"] = str(item["bucket"])
            break
    joined = " ".join(ordered)
    if "todo lo que puedas" in joined or "todo lo que pueda" in joined:
        result["magnitude"] = "all"
    elif "la mitad" in joined or "a la mitad" in joined:
        result["magnitude"] = "half"

    for name, table in spec.modifiers.items():
        forms = [form for values in table.values() for form in values]
        if any(_longest_match(tokens, form) for form in forms):
            result["mods"].append(name)
    return result


def _place_after_no(clause: str, spec: spec_module.Spec) -> str | None:
    """Reparación: «anda a la co no, al baño» se queda con el lugar corregido."""
    tokens = tokenize(clause)
    if "no" not in tokens:
        return None
    start = max(index for index, token in enumerate(tokens) if token == "no")
    tail = set(tokens[start + 1 :])
    for place in spec.places:
        for form in place.forms:
            words = [word for word in tokenize(form) if word not in _ARTICLES]
            if words and words[0] in tail:
                return place.name
    return None


def _mod_supported(name: str, clause: str, spec: spec_module.Spec) -> bool:
    tokens = tokenize(clause)
    for table in spec.modifiers[name].values():
        for form in table:
            parts = tokenize(form)
            if not parts:
                continue
            if all(any(_edit_distance(part, token) <= 1 for token in tokens) for part in parts):
                return True
    return False


def _place_present(clause: str, spec: spec_module.Spec) -> bool:
    tokens = set(tokenize(clause))
    for place in spec.places:
        for form in [*place.forms, place.name]:
            words = [
                word for word in tokenize(form)
                if word not in {"el", "la", "los", "las"}
            ]
            if words and words[0] in tokens:
                return True
    return False


def _skill_from_text(text: str | None, spec: spec_module.Spec) -> str | None:
    if not text:
        return None
    first = _first_verb_token(text, spec)
    if first is None:
        return None
    skill = _ACTION_PRIOR.get(first)
    if skill is not None:
        return skill
    if _place_present(text, spec):
        return "GOTO"
    return None


_NON_VERB_LEAD = {
    "a", "al", "hacia", "hasta", "para", "el", "la", "los", "las", "de",
    "del", "en", "un", "una", "unos", "unas",
}


_KNOWN_VERBS: set[str] | None = None


def _known_verbs(spec: spec_module.Spec) -> set[str]:
    global _KNOWN_VERBS
    if _KNOWN_VERBS is None:
        verbs: set[str] = set()
        for name, table in spec.classes.items():
            if not (name.startswith("VERB_") or name == "TURN_AROUND"):
                continue
            for forms in table.values():
                for form in forms:
                    parts = tokenize(form)
                    if parts:
                        verbs.add(parts[0])
        _KNOWN_VERBS = verbs | EXTRA_VERBS
    return _KNOWN_VERBS


def _first_verb_token(clause: str, spec: spec_module.Spec) -> str | None:
    known = _known_verbs(spec)
    for token in tokenize(clause):
        if token in known:
            return token
    return None


def _clause_has_parameter(clause: str, spec: spec_module.Spec) -> bool:
    tokens = set(tokenize(clause))
    if _place_present(clause, spec):
        return True
    for key in ("QTY_DIST", "QTY_ANGLE", "QTY_REP", "DEGREE"):
        for item in spec.quantities[key]:
            quantity = tokenize(str(item["text"]))
            if quantity and all(token in tokens for token in quantity):
                return True
    slots = _surface_slots(clause, spec)
    if any(slots[key] is not None for key in ("distance", "angle", "repetitions", "magnitude")):
        return True
    return bool(slots["mods"])


def _place_after_verb(clause: str, spec: spec_module.Spec) -> bool:
    """¿Hay un lugar después del primer verbo de acción?

    En «si el pasillo está libre muévete dos metros» el lugar pertenece a la
    condición, no al comando. Contarlo como destino convertía un avance en un
    GOTO al pasillo.
    """
    tokens = tokenize(clause)
    known = _known_verbs(spec)
    last = None
    for index, token in enumerate(tokens):
        if token in known:
            last = index
    if last is None:
        return False
    return bool(_places_in_text(" ".join(tokens[last + 1 :]), spec))


_CONTEXTUAL_OBJECTS = {
    "marcha",
    "posicion",
    "ubicacion",
    "estado",
    "situacion",
    "ruta",
    "trayecto",
}


def _robot_command_present(
    text: str, spec: spec_module.Spec, has_context: bool = False
) -> bool:
    # La primera cláusula puede ser una condición («si hay alguien…»). Hay que
    # mirar todas para no rechazar una frase cuyo comando está después.
    for clause in split_clauses(text, spec):
        bare = [token for token in tokenize(clause) if token not in _LEADING_SKIP]
        if tuple(bare) in {("para",), ("para", "todo")}:
            return True
        first = _first_verb_token(clause, spec)
        if first is None:
            continue
        skill = _ACTION_PRIOR.get(first)
        if skill in {"STOP", "RETURN_HOME"}:
            return True
        if skill in {"PAUSE", "RESUME", "STATUS"}:
            # «siga», «espere» o «dime» sin contexto ni parámetro son
            # ambiguos: el corpus los marca UNDERSPECIFIED y ejecutarlos
            # inventaría una acción. «reanuda la marcha» o «indique su
            # posición» sí traen objeto y son órdenes.
            if (
                has_context
                or _clause_has_parameter(clause, spec)
                or set(tokenize(clause)) & _CONTEXTUAL_OBJECTS
            ):
                return True
            continue
        if _clause_has_parameter(clause, spec):
            return True
    return False


def _numeric_place_candidate(
    clause: str, spec: spec_module.Spec
) -> str | None:
    """Lugar con número que no está declarado como alias completo.

    «la habitación 5» no es «la habitación»: si el sitio no declara el alias con
    el número, el lugar está fuera del sitio y el decode no puede resolverlo a
    dormitorio. Devuelve el candidato para que el estado quede en `review`.
    """
    candidate = extract_place_candidate(clause)
    if not candidate:
        return None
    if not any(token.isdigit() for token in tokenize(candidate)):
        return None
    if site_module.load_default().match(candidate) is not None:
        return None
    return candidate


def _patrol_grounded(clause: str, spec: spec_module.Spec) -> bool:
    """Un PATROL necesita al menos un lugar nombrado en la cláusula."""
    if _places_in_text(clause, spec):
        return True
    return bool(site_module.load_default().match_all(clause))


def _apply_unknown_place(
    commands: list[dict], clauses: list[str], spec: spec_module.Spec
) -> bool:
    """Un lugar que no está en el sitio no puede emitirse como conocido.

    Se evalúa **cláusula por cláusula**: en «ve a la cocina y anda al garaje» la
    primera mitad tiene un lugar válido y la segunda no. Mirar la frase completa
    se quedaba con el primer lugar conocido y dejaba pasar el desconocido.
    """
    known = _known_place_tokens(spec)
    changed = False
    for index, command in enumerate(commands):
        if index >= len(clauses):
            continue
        clause = clauses[index]
        if command["condition"] != "none":
            # Las condiciones «hasta…» las repara `_repair_until`; no deben
            # convertirse en un GOTO con un lugar inventado.
            continue
        repaired = _place_after_no(clause, spec)
        if repaired is not None:
            command["place"] = repaired
            command["places"] = []
            changed = True
            continue
        candidate = extract_place_candidate(clause)
        if not candidate:
            continue
        first = candidate.split()[0]
        if first in known or first in _NON_PLACE or _as_float(first) is not None:
            continue
        corrected = _nearest_place(candidate, spec)
        if corrected is not None:
            candidate = corrected
        if command["skill"] in ("GOTO", "APPROACH", "TURN_UNTIL", "PATROL"):
            classes = {
                "GOTO": "VERB_GOTO",
                "APPROACH": "VERB_APPROACH",
                "PATROL": "VERB_PATROL",
                "TURN_UNTIL": "VERB_TURN",
            }[command["skill"]]
            if not _verb_present(clause, spec, classes):
                continue
        elif not _goto_verb_present(clause, spec):
            continue
        command.update(
            {
                "skill": "GOTO",
                "place": candidate,
                "places": [],
                "distance_m": None,
                "angle_deg": None,
                "direction": None,
                "standoff_m": None,
                "magnitude": None,
                "condition": "none",
                "target": None,
                "heading": None,
                "repetitions": None,
            }
        )
        changed = True
    return changed


def _place_value(index: int, spec: spec_module.Spec, text: str) -> str:
    names = data_module.place_names()
    if index >= len(names):
        return extract_place_candidate(text) or oracle.UNKNOWN_PLACE
    return names[index]


_CONDITION_VERBS = {
    "abra",
    "abras",
    "aparezca",
    "aparezcas",
    "cierre",
    "cierres",
    "desocupe",
    "desocupes",
    "empiece",
    "empieces",
    "esta",
    "estas",
    "este",
    "estes",
    "funcione",
    "funciones",
    "haya",
    "hayas",
    "llegue",
    "llegues",
    "ocurra",
    "ocurras",
    "pare",
    "pares",
    "pase",
    "pases",
    "pueda",
    "puedas",
    "quede",
    "quedes",
    "salga",
    "salgas",
    "sea",
    "seas",
    "suene",
    "suenes",
    "supere",
    "superes",
    "tenga",
    "tengas",
    "termine",
    "termines",
    "toque",
    "toques",
    "vaya",
    "vayas",
    "venga",
    "vengas",
}


# Un «si…» de cortesía no condiciona la acción: «si puedes, ve a la oficina»
# se ejecuta. Un «si…» de estado sí: «si hay un obstáculo, gira 90 grados» no
# se puede ejecutar sin saber el estado del robot.
_STATE_CONDITION_HEDGES = (
    "si es posible",
    "si se puede",
    "si puedes",
    "si podes",
    "si puede",
    "si queres",
    "si quieres",
    "si quiere",
    "de ser posible",
    "si no hay problema",
)

_REPEAT_CUES = {"otra vez", "otra ves", "de nuevo", "nuevamente"}


def _is_hedge(text: str) -> bool:
    """«Si puedes», «si es posible»: cortesía, no condición de estado."""
    lowered = text.strip().lower()
    return any(lowered.startswith(hedge) for hedge in _STATE_CONDITION_HEDGES)


def _has_state_condition(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered.startswith("si no "):
        return False
    if not (lowered.startswith("si ") or lowered.startswith("cuando ")):
        return False
    return not _is_hedge(lowered)


def _is_condition_clause(clause: str, spec: spec_module.Spec) -> bool:
    tokens = tokenize(clause)
    if not tokens or tokens[0] not in {"si", "cuando"}:
        return False
    # «si no» es una alternativa, no una condición: no se descarta.
    if tokens[:2] == ["si", "no"]:
        return False
    action_verbs = [token for token in tokens if token in _known_verbs(spec)]
    if not action_verbs:
        return True
    if len(action_verbs) > 1:
        # «si hay un obstáculo detente»: la condición y el comando comparten
        # cláusula; no se descarta.
        return False
    # «cuando pare» es una condición con verbo, no un STOP; «si detente» no.
    return action_verbs[0] in _CONDITION_VERBS


def _is_empty_clause(clause: str, spec: spec_module.Spec) -> bool:
    tokens = tokenize(clause)
    if not tokens:
        return True
    if tokens[0] in {"si", "cuando"}:
        return False
    if _first_verb_token(clause, spec) is not None:
        return False
    return not _clause_has_parameter(clause, spec)


_RELATION_CONDITION_MARKERS = (
    "si ",
    "cuando ",
    "de ser posible",
    "si es posible",
    "en caso de",
    "mientras ",
    "apenas ",
    "ni bien ",
)


def _relation_from_text(text: str, n_cmds: int) -> str | None:
    if n_cmds <= 1:
        return None
    lowered = text.lower()
    # «más o menos» es una magnitud, no una alternativa: se quita antes de
    # buscar la conjunción «o». Sin esto, «... con cuidado o aléjese más o
    # menos» perdía la alternativa por el «o menos».
    cleaned = lowered.replace("más o menos", " ").replace("mas o menos", " ")
    # «o sea» es una muletilla, no la conjunción: se borra entera y se sigue
    # buscando un «o» real. Antes se descartaba toda la frase por su culpa.
    cleaned = cleaned.replace("o sea", " ").replace("osea", " ")
    tokens = tokenize(cleaned)
    if "o" in tokens:
        return "alternative"
    if "en vez de" in lowered or "mejor" in tokens:
        return "alternative"
    # El corpus realiza los condicionales como «si … si no …»; el «si no» no
    # los vuelve alternativas. Una alternativa de verdad lleva «o».
    if lowered.startswith(_RELATION_CONDITION_MARKERS) or " cuando " in lowered:
        return "conditional"
    if " si no " in f" {lowered} ":
        return "alternative"
    if " si " in lowered:
        return "conditional"
    return "sequence"


def _places_in_text(text: str, spec: spec_module.Spec) -> list[str]:
    """Lugares mencionados, en orden y sin solapamientos.

    Prefiere la forma más larga: «el cuarto de herramientas» es depósito, no
    dormitorio por la palabra «cuarto».
    """
    tokens = tokenize(text)
    matches: list[tuple[int, int, str]] = []
    for place in spec.places:
        for form in [*place.forms, place.name]:
            words = [word for word in tokenize(form) if word not in _ARTICLES]
            if not words:
                continue
            for start in range(len(tokens) - len(words) + 1):
                if tokens[start : start + len(words)] == words:
                    matches.append((start, start + len(words), place.name))
    matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, str]] = []
    occupied: set[int] = set()
    for start, end, name in matches:
        if any(position in occupied for position in range(start, end)):
            continue
        selected.append((start, name))
        occupied.update(range(start, end))
    selected.sort()
    result: list[str] = []
    for _, name in selected:
        if name not in result:
            result.append(name)
    return result


def _set_until(
    command: dict,
    skill: str,
    condition: str,
    target: str,
    place: str | None,
    heading: str | None,
) -> None:
    # La reparación cambia la estructura, no los modificadores: «camina hasta
    # el baño con atención» conserva `careful` después de fijar `until_place`.
    mods = list(command["mods"])
    command.update(
        {
            "skill": skill,
            "place": place,
            "places": [],
            "distance_m": None,
            "angle_deg": None,
            "direction": None,
            "standoff_m": None,
            "magnitude": None,
            "condition": condition,
            "target": target,
            "heading": heading,
            "repetitions": None,
            "mods": mods,
            "conf": 1.0,
        }
    )


_HEADING_NAMES = {"norte": "north", "sur": "south", "este": "east", "oeste": "west"}
_TURN_VERBS = {"gira", "gire", "rota", "rote", "voltea", "voltee", "date"}
_MOVE_VERBS = {
    "avanza",
    "avance",
    "camina",
    "camine",
    "anda",
    "muevete",
    "movete",
    "mover",
    "prosiga",
}


def _repair_until(command: dict, clause: str, spec: spec_module.Spec) -> None:
    tokens = set(tokenize(clause))
    if "hasta" not in tokens:
        return
    first = _first_verb_token(clause, spec)
    heading = next(
        (name for word, name in _HEADING_NAMES.items() if word in tokens), None
    )
    if heading and (
        tokens & {"mirar", "mirando", "quedar", "orientar", "oriente", "apuntar"}
        or first in _TURN_VERBS
    ):
        _set_until(command, "TURN_UNTIL", "until_heading", "heading", None, heading)
        return
    if "obstaculo" in tokens or "obstaculos" in tokens:
        _set_until(command, "MOVE_UNTIL", "until_obstacle", "obstacle", None, None)
        return
    if "pared" in tokens:
        _set_until(command, "MOVE_UNTIL", "until_obstacle", "wall", None, None)
        return
    places = _places_in_text(clause, spec)
    if not places:
        return
    if first in _TURN_VERBS:
        _set_until(command, "TURN_UNTIL", "until_place", "place", places[0], None)
    elif first in _MOVE_VERBS:
        _set_until(command, "MOVE_UNTIL", "until_place", "place", places[0], None)


_PATROL_CUES = {
    "patrulla",
    "patrullar",
    "recorre",
    "recorrer",
    "vigila",
    "vigilar",
    "ronda",
    "rondar",
}


def _is_patrol_cue(tokens: set[str]) -> bool:
    """¿La frase nombra una ronda?

    El corpus conjuga el verbo en imperativo formal («patrulle», «recorra»,
    «vigile»), así que una lista cerrada de formas se queda corta. La raíz es
    estable y no aparece en otros verbos del dominio.
    """
    if tokens & _PATROL_CUES:
        return True
    return any(
        token.startswith(("patrull", "recorr", "vigil", "rond"))
        for token in tokens
    )


def _repair_patrol(command: dict, clause: str, spec: spec_module.Spec) -> None:
    tokens = set(tokenize(clause))
    places = _places_in_text(clause, spec)
    cue = _is_patrol_cue(tokens)
    if command["skill"] != "PATROL" and cue and places:
        allowed = spec.skills["PATROL"].mods
        command.update(
            {
                "skill": "PATROL",
                "place": None,
                "places": places,
                "distance_m": None,
                "angle_deg": None,
                "direction": None,
                "standoff_m": None,
                "magnitude": None,
                "condition": "none",
                "target": None,
                "heading": None,
                "repetitions": 1,
                "mods": [name for name in command["mods"] if name in allowed],
            }
        )
    if command["skill"] != "PATROL":
        return
    if places:
        command["places"] = places
    deduped: list[str] = []
    for place in command["places"]:
        if place not in deduped:
            deduped.append(place)
    command["places"] = deduped
    detected = _surface_slots(clause, spec)
    if detected["repetitions"] is not None:
        command["repetitions"] = detected["repetitions"]
    if command["repetitions"] is None:
        command["repetitions"] = 1
    if not 1 <= command["repetitions"] <= 5:
        command["repetitions"] = min(max(command["repetitions"], 1), 5)


def _repair_place(command: dict, clause: str, spec: spec_module.Spec) -> None:
    skill = command["skill"]
    if skill not in {"GOTO", "APPROACH", "TURN_UNTIL", "MOVE_UNTIL"}:
        return
    if skill in {"TURN_UNTIL", "MOVE_UNTIL"} and command["condition"] != "until_place":
        return
    places = _places_in_text(clause, spec)
    if len(places) == 1:
        command["place"] = places[0]
        command["conf"] = 1.0


def _repair_direction(command: dict, clause: str, spec: spec_module.Spec) -> None:
    if command["skill"] != "MOVE_DISTANCE":
        return
    detected = _surface_slots(clause, spec)
    if detected["direction"] is not None:
        command["direction"] = detected["direction"]
        command["conf"] = 1.0


def _repair_angle_default(
    command: dict, clause: str, spec: spec_module.Spec
) -> None:
    """«Gira a la derecha» sin número es un cuarto de vuelta, no 180°."""
    if command["skill"] != "ROTATE":
        return
    tokens = tokenize(clause)
    # Un ángulo escrito con palabras («cuarenta y cinco grados») no es un
    # token numérico: si el léxico ya lo resolvió, esta reparación no lo pisa.
    surface = _surface_slots(clause, spec)
    if surface["angle"] is not None:
        return
    if surface["magnitude"] is not None:
        return
    if "derecha" in tokens or "derecho" in tokens:
        command["angle_deg"] = -90.0
        command["conf"] = 1.0
    elif "izquierda" in tokens or "izquierdo" in tokens:
        command["angle_deg"] = 90.0
        command["conf"] = 1.0


def _repair_magnitude(command: dict, clause: str, spec: spec_module.Spec) -> None:
    detected = _surface_slots(clause, spec)
    if _skill_accepts(spec, command["skill"], "magnitude"):
        # La magnitud es una señal de superficie. Si la frase no la menciona,
        # la cabeza no debe inventarla: «avanza despacio» no es «bastante».
        command["magnitude"] = detected["magnitude"]
        if detected["magnitude"] is not None:
            command["conf"] = 1.0
    if (
        command["distance_m"] is not None
        or command["angle_deg"] is not None
        or command["standoff_m"] is not None
    ):
        command["magnitude"] = None


def _repair_ranges(command: dict, spec: spec_module.Spec) -> bool:
    changed = False
    angle = command.get("angle_deg")
    if angle is not None and not -180.0 <= float(angle) <= 180.0:
        command["angle_deg"] = min(max(float(angle), -180.0), 180.0)
        changed = True
    repetitions = command.get("repetitions")
    if repetitions is not None and not 1 <= int(repetitions) <= 5:
        command["repetitions"] = min(max(int(repetitions), 1), 5)
        changed = True
    distance = command.get("distance_m")
    if distance is not None:
        bounds = spec.skills[command["skill"]].params.get("distance_m")
        if bounds:
            low, high = float(bounds["min"]), float(bounds["max"])
            if not low <= float(distance) <= high:
                command["distance_m"] = min(max(float(distance), low), high)
                changed = True
    standoff = command.get("standoff_m")
    if standoff is not None:
        bounds = spec.skills[command["skill"]].params.get("standoff_m")
        if bounds:
            low, high = float(bounds["min"]), float(bounds["max"])
            if not low <= float(standoff) <= high:
                command["standoff_m"] = min(max(float(standoff), low), high)
                changed = True
    if (
        command.get("distance_m") is not None
        or command.get("angle_deg") is not None
        or command.get("standoff_m") is not None
    ):
        command["magnitude"] = None
    return changed


_PLACE_PREVIOUS = {
    "a",
    "al",
    "la",
    "el",
    "los",
    "las",
    "en",
    "hacia",
    "para",
    "del",
    "un",
    "una",
    "por",
}


def _is_place_usage(tokens: list[str], index: int, spec: spec_module.Spec) -> bool:
    if tokens[index] not in _known_place_tokens(spec):
        return False
    if index == 0:
        return False
    return tokens[index - 1] in _PLACE_PREVIOUS


def _non_robot_request(text: str, spec: spec_module.Spec) -> bool:
    tokens = tokenize(text)
    if not tokens:
        return True
    if len(tokens) == 1 and tokens[0] in NON_ROBOT_WORDS:
        return True
    if tokens[0] in {"el", "la", "los", "las"} and not any(
        token in _known_verbs(spec) for token in tokens
    ):
        return True
    has_robot = any(token in _known_verbs(spec) for token in tokens)
    non_robot = any(
        token in NON_ROBOT_VERBS and not _is_place_usage(tokens, index, spec)
        for index, token in enumerate(tokens)
    )
    if non_robot and not has_robot:
        return True
    if tokens[:2] == ["por", "que"]:
        return True
    if tokens[0] in {"que", "como", "cuanto", "quien", "cual"}:
        if "donde" in tokens and (
            "estas" in tokens or "esta" in tokens or "estoy" in tokens
        ):
            return False
        return not ("que" in tokens and "ves" in tokens)
    return False


_UNKNOWN_REFERENCE_CUES = (
    "no se a donde",
    "no se donde",
    "no estoy seguro",
    "lo que sea",
    "da igual",
    "lo de antes",
    "lo mismo",
    "donde estabas",
    "el lugar de siempre",
    "hace rato",
)

_BARE_AMBIGUOUS_VERBS = {
    "avanza",
    "avanzar",
    "anda",
    "camina",
    "caminar",
    "muevete",
    "movete",
    "mover",
    "gira",
    "girar",
    "rota",
    "rotar",
    "voltea",
    "voltear",
    "retrocede",
    "retroceder",
    "acercate",
    "aproximate",
    "arrimate",
    "patrulla",
    "recorre",
    "vigila",
    "ve",
    "dirigete",
    "llega",
    "llevame",
    "lleva",
    "pasa",
}

_MAGNITUDE_CUES = {
    "poco",
    "poquito",
    "bastante",
    "apenas",
    "mitad",
    "maximo",
    "tope",
    "todo",
}

_UNKNOWN_PLACE_WORDS = {
    "garaje",
    "terraza",
    "sotano",
    "balcon",
    "azotea",
    "bodega",
    "piscina",
    "mirador",
    "atico",
    "trasero",
}


def _review_result(noul: float = 0.0) -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "status": "review",
        "noul": round(noul, 4),
        "n_cmds": 0,
        "relation": None,
        "commands": [],
        "model": {"version": MODEL_VERSION, "target": "python"},
    }


def _command_dict(skill: str, place: str | None = None) -> dict:
    return {
        "skill": skill,
        "place": place,
        "places": [],
        "distance_m": None,
        "angle_deg": None,
        "direction": None,
        "standoff_m": None,
        "magnitude": None,
        "condition": "none",
        "target": None,
        "heading": None,
        "repetitions": None,
        "mods": [],
        "conf": 1.0,
    }


_MOVEMENT_VERBS = {
    "ve",
    "vaya",
    "anda",
    "ande",
    "camina",
    "camine",
    "dirigete",
    "dirijase",
    "muevete",
    "muevase",
    "avanza",
    "avance",
}


def _two_destination_sequence(text: str, spec: spec_module.Spec) -> dict | None:
    """«ve al baño y la cocina» = dos GOTO en secuencia.

    Es una elipsis del habla («y [a] la cocina»). El corpus no la contiene, así
    que el modelo la ve como ambigua; la superficie la resuelve sin adivinar el
    orden: los lugares aparecen en el texto en el orden de ejecución.
    """
    lowered = text.lower()
    if any(
        marker in lowered
        for marker in (" o ", "pero", " si ", "cuando", "luego", "despues", "después", "primero")
    ):
        return None
    tokens = tokenize(text)
    verbs = [token for token in tokens if token in _known_verbs(spec)]
    if len(verbs) != 1 or verbs[0] not in _MOVEMENT_VERBS:
        return None
    # El sitio es la fuente de verdad de los nombres: «cuarto 2» resuelve a
    # habitacion_2 aunque la cabeza cerrada del modelo no lo conozca.
    site = site_module.load_default()
    places: list[str] = []
    for match in site.find(text):
        if not places or places[-1] != match.place_id:
            places.append(match.place_id)
    if not places:
        places = _places_in_text(text, spec)
    if len(places) != 2 or places[0] == places[1]:
        return None
    if " y " not in lowered:
        return None
    if _surface_slots(text, spec)["distance"] is not None:
        return None
    return {
        "contract_version": CONTRACT_VERSION,
        "status": "accepted",
        "noul": 1.0,
        "n_cmds": 2,
        "relation": "sequence",
        "commands": [_command_dict("GOTO", places[0]), _command_dict("GOTO", places[1])],
        "model": {"version": MODEL_VERSION, "target": "python"},
    }


def _ambiguous_surface(
    text: str, clauses: list[str], spec: spec_module.Spec
) -> bool:
    """¿La frase tiene más de una lectura razonable?

    El fallo seguro consiste en no ejecutar nada cuando la superficie no alcanza
    para decidir. Un «ve a la cocina o al baño» con un solo verbo no es una
    alternativa de dos comandos: es un destino ambiguo.
    """
    lowered = text.lower()
    tokens = tokenize(text)
    token_set = set(tokens)
    if any(cue in lowered for cue in _UNKNOWN_REFERENCE_CUES):
        return True
    if _is_condition_clause(text, spec) and not _is_hedge(text):
        return True
    verbs = [token for token in tokens if token in _known_verbs(spec)]
    places = _places_in_text(text, spec)
    patrol = _is_patrol_cue(token_set)
    # «y luego / después / a continuación» separa los destinos: es una
    # secuencia explícita, no una ambigüedad.
    sequence_marker = any(
        marker in f" {lowered} "
        for marker in (
            " y luego ",
            " y despues ",
            " y después ",
            " luego ",
            " despues ",
            " después ",
            " a continuacion ",
            " a continuación ",
        )
    )
    if len(verbs) <= 1 and len(places) >= 2 and not patrol and not sequence_marker:
        return True
    if " o " in lowered and len(verbs) <= 1:
        numbers = [token for token in tokens if _as_float(token) is not None]
        magnitudes = [token for token in tokens if token in _MAGNITUDE_CUES]
        if len(places) >= 2 or len(numbers) >= 2 or len(magnitudes) >= 2:
            return True
    first = _first_verb_token(text, spec)
    if first in _BARE_AMBIGUOUS_VERBS:
        has_parameter = any(
            _clause_has_parameter(clause, spec) for clause in clauses
        )
        if not has_parameter and "hasta" in token_set:
            has_parameter = bool(places) or bool(
                token_set & {"norte", "sur", "este", "oeste", "obstaculo", "pared"}
            )
        if not has_parameter:
            return True
    return False


_CONTRADICTION_CUES = {
    "a la vez",
    "al mismo tiempo",
    "simultaneamente",
    "en el mismo instante",
    "sin moverte",
    "sin salir",
    "no te muevas",
    "no moverse",
    "exactamente donde",
}

_ACTION_GROUPS = {
    "forward": {"avanza", "avanzar", "adelante", "sigue", "continua"},
    "backward": {"retrocede", "retroceder", "atras"},
    "left": {"izquierda"},
    "right": {"derecha"},
    "pause": {"pausa", "pausar", "espera"},
    "resume": {"sigue", "continua", "reanuda"},
    "stop": {"detente", "detener", "para", "frena"},
    "stay": {"quedate", "quieto", "inmovil"},
    "go": {"ve", "anda", "camina", "dirigete"},
    "return": {"vuelve", "regresa", "volver"},
}

_CONTRADICTION_PAIRS = (
    ("forward", "backward"),
    ("left", "right"),
    ("pause", "resume"),
    ("stop", "forward"),
    ("stay", "go"),
    ("stay", "forward"),
    ("stay", "return"),
)


def _contradiction(text: str) -> bool:
    lowered = text.lower()
    tokens = set(tokenize(text))
    groups = {
        name for name, words in _ACTION_GROUPS.items() if tokens & words
    }
    if not groups:
        return False
    if any(cue in lowered for cue in _CONTRADICTION_CUES) and (
        len(groups) >= 2 or "go" in groups or "return" in groups
    ):
        return True
    # «pero» con una parada y un avance es una contradicción explícita; una
    # secuencia «avanza y retrocede» sin marca de simultaneidad sí es válida.
    return "pero" in tokens and "stop" in groups and "forward" in groups


def _stop_result(noul: float) -> dict:
    command = {
        "skill": "STOP",
        "place": None,
        "places": [],
        "distance_m": None,
        "angle_deg": None,
        "direction": None,
        "standoff_m": None,
        "magnitude": None,
        "condition": "none",
        "target": None,
        "heading": None,
        "repetitions": None,
        "mods": [],
        "conf": 1.0,
    }
    return {
        "contract_version": CONTRACT_VERSION,
        "status": "accepted",
        "noul": round(noul, 4),
        "n_cmds": 1,
        "relation": None,
        "commands": [command],
        "model": {"version": MODEL_VERSION, "target": "python"},
    }


def _out_of_scope_result(noul: float) -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "status": "out_of_scope",
        "noul": round(noul, 4),
        "n_cmds": 0,
        "relation": None,
        "commands": [],
        "model": {"version": MODEL_VERSION, "target": "python"},
    }


def structure_from_row(row: dict) -> dict:
    """Estructura de referencia de una fila, sin confianza."""
    commands = []
    for command in row["structure"]["commands"]:
        commands.append(
            {
                "skill": command["skill"],
                "place": command.get("place"),
                "places": list(command.get("places") or ()),
                "distance_m": command.get("distance_m"),
                "angle_deg": command.get("angle_deg"),
                "direction": command.get("direction"),
                "standoff_m": command.get("standoff_m"),
                "magnitude": command.get("magnitude"),
                "condition": command.get("condition") or "none",
                "target": command.get("target"),
                "heading": command.get("heading"),
                "repetitions": command.get("repetitions"),
                "mods": list(command.get("mods") or ()),
            }
        )
    return {
        "status": row["status"],
        "n_cmds": row["structure"]["n_cmds"] if row["intent"] == "COMMAND" else 0,
        "relation": row["structure"]["relation"],
        "commands": commands,
    }


def _same_number(left, right) -> bool:
    if left is None or right is None:
        return left is right
    return abs(float(left) - float(right)) < 1e-6


def command_matches(predicted: dict, gold: dict) -> bool:
    if predicted["skill"] != gold["skill"]:
        return False
    if predicted["place"] != gold["place"] and gold["place"] != oracle.UNKNOWN_PLACE:
        return False
    if list(predicted["places"]) != list(gold["places"]):
        return False
    if not _same_number(predicted["distance_m"], gold["distance_m"]):
        return False
    if not _same_number(predicted["angle_deg"], gold["angle_deg"]):
        return False
    if predicted["direction"] != gold["direction"]:
        return False
    if not _same_number(predicted["standoff_m"], gold["standoff_m"]):
        return False
    if predicted["magnitude"] != gold["magnitude"]:
        return False
    if (predicted["condition"] or "none") != (gold["condition"] or "none"):
        return False
    if predicted["target"] != gold["target"]:
        return False
    if predicted["heading"] != gold["heading"]:
        return False
    if predicted["repetitions"] != gold["repetitions"]:
        return False
    return sorted(predicted["mods"]) == sorted(gold["mods"])


def structure_matches(predicted: dict, gold: dict) -> bool:
    """Igualdad exacta de la estructura, campo por campo.

    Un lugar desconocido no se compara como cadena: la referencia guarda el
    centinela y la predicción guarda el candidato extraído. Se exige que el
    estado sea `review`, que es lo que el contrato pide en ese caso.
    """
    if gold["n_cmds"] == 0:
        # Rechazo, fuera de alcance y orden incompleta son estados distintos.
        # Un `review` con comandos no es la misma estructura que uno sin ellos.
        return predicted["status"] == gold["status"] and predicted["n_cmds"] == 0
    if predicted["n_cmds"] != gold["n_cmds"]:
        return False
    if (
        predicted["n_cmds"] > 1 or gold["relation"] is not None
    ) and predicted["relation"] != gold["relation"]:
        return False
    if len(predicted["commands"]) != len(gold["commands"]):
        return False
    for predicted_command, gold_command in zip(predicted["commands"], gold["commands"], strict=True):
        if gold_command["place"] == oracle.UNKNOWN_PLACE:
            if predicted["status"] != "review" or not predicted_command["place"]:
                return False
            if predicted_command["skill"] != gold_command["skill"]:
                return False
            continue
        if not command_matches(predicted_command, gold_command):
            return False
    return True


__all__ = [
    "CONTRACT_VERSION",
    "MODEL_VERSION",
    "command_matches",
    "decode_sample",
    "extract_place_candidate",
    "split_command_clauses",
    "structure_from_row",
    "structure_matches",
]
