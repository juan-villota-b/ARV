"""Oráculo del corpus: valida que cada fila cumpla el contrato y que el texto
exprese de verdad la estructura declarada.

No es un parser lingüístico. Es un verificador de evidencia: comprueba que cada
dato de la etiqueta tenga una huella en la superficie (el lugar, la cantidad, el
modificador, la condición). Un generador puede equivocarse y producir "andá a la
cocina" con etiqueta `bano`; eso se detecta acá, no entrenando.

Las filas perturbadas no se re-verifican: la perturbación cambia la superficie y
puede destruir la huella (una palabra cortada ya no coincide con el léxico). Su
estructura se hereda de una fila que sí pasó el oráculo.
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import realize as realize_module  # noqa: E402
from corpus import spec as spec_module  # noqa: E402
from text import normalize  # noqa: E402

UNKNOWN_PLACE = "__unknown__"


def _norm(text: str) -> str:
    return " ".join(normalize(text).split())


def _forms(spec: spec_module.Spec, class_name: str) -> set[str]:
    table = spec.classes[class_name]
    return {_norm(form) for forms in table.values() for form in forms}


def _verb_classes(spec: spec_module.Spec, skill_name: str) -> list[str]:
    classes: set[str] = set()
    for pattern in spec.skills[skill_name].patterns:
        for token in pattern:
            if token.startswith("VERB_") or token == "TURN_AROUND":
                classes.add(token)
    return sorted(classes)


def skill_verb_forms(spec: spec_module.Spec, skill_name: str) -> set[str]:
    forms: set[str] = set()
    for class_name in _verb_classes(spec, skill_name):
        forms |= _forms(spec, class_name)
    return forms


def _place_forms(spec: spec_module.Spec, place_name: str) -> set[str]:
    """Formas del lugar, incluyendo el sustantivo suelto.

    El texto realiza la contracción ("al pasillo"), así que buscar " el pasillo "
    fallaría aunque el lugar esté. El sustantivo sin artículo aparece igual en la
    forma contraída y en la forma con artículo.
    """
    for place in spec.places:
        if place.name == place_name:
            forms = {_norm(form) for form in place.forms}
            for form in list(forms):
                for article in ("el ", "la "):
                    if form.startswith(article):
                        forms.add(form[len(article):])
            return forms
    return set()


def _quantity_forms(spec: spec_module.Spec, value: float) -> set[str]:
    return {
        _norm(str(item["text"]))
        for item in spec.quantities["QTY_DIST"]
        if abs(float(item["value"]) - value) < 1e-9
    }


def _angle_forms(spec: spec_module.Spec, angle: float) -> set[str]:
    forms = {
        _norm(str(item["text"]))
        for item in spec.quantities["QTY_ANGLE"]
        if abs(float(item["value"]) - abs(angle)) < 1e-9
    }
    if abs(abs(angle) - 180.0) < 1e-9:
        # "date la vuelta" también expresa un giro de 180 grados.
        forms |= _forms(spec, "TURN_AROUND")
    return forms


def _degree_forms(spec: spec_module.Spec, bucket: str) -> set[str]:
    return {
        _norm(str(item["text"]))
        for item in spec.quantities["DEGREE"]
        if item["bucket"] == bucket
    }


def _mod_forms(spec: spec_module.Spec, name: str) -> set[str]:
    return {_norm(form) for forms in spec.modifiers[name].values() for form in forms}


def _condition_forms(spec: spec_module.Spec, command: realize_module.Command) -> set[str]:
    if command.condition == "until_place":
        return _forms(spec, "COND_PLACE")
    if command.condition == "until_heading":
        return _forms(spec, "COND_HEADING")
    if command.condition == "until_obstacle":
        class_name = "COND_WALL" if command.target == "wall" else "COND_OBSTACLE"
        return _forms(spec, class_name)
    return set()


def _heading_forms(spec: spec_module.Spec, heading: str) -> set[str]:
    table = spec.classes["HEADING"]
    # El léxico no guarda el nombre canónico del rumbo; se deriva del formulario.
    by_name = {
        "north": {"el norte", "norte"},
        "south": {"el sur", "sur"},
        "east": {"el este", "este"},
        "west": {"el oeste", "oeste"},
    }
    del table
    return {_norm(form) for form in by_name[heading]}


def _contains_any(text: str, forms: set[str]) -> bool:
    padded = f" {text} "
    return any(f" {form} " in padded for form in forms if form)


def evidence_errors(
    spec: spec_module.Spec,
    structure: realize_module.Structure,
    text: str,
) -> list[str]:
    """Huellas que faltan en el texto para la estructura declarada."""
    normalized = _norm(text)
    errors: list[str] = []

    for index, command in enumerate(structure.commands):
        if not _contains_any(normalized, skill_verb_forms(spec, command.skill)):
            errors.append(f"c{index}:verb:{command.skill}")
        if (
            command.place
            and command.place != UNKNOWN_PLACE
            and not _contains_any(normalized, _place_forms(spec, command.place))
        ):
            errors.append(f"c{index}:place:{command.place}")
        for place in command.places:
            if not _contains_any(normalized, _place_forms(spec, place)):
                errors.append(f"c{index}:place:{place}")
        if command.distance_m is not None and not _contains_any(
            normalized, _quantity_forms(spec, command.distance_m)
        ):
            errors.append(f"c{index}:distance:{command.distance_m}")
        if command.standoff_m is not None and not _contains_any(
            normalized, _quantity_forms(spec, command.standoff_m)
        ):
            errors.append(f"c{index}:standoff:{command.standoff_m}")
        if command.angle_deg is not None and not _contains_any(
            normalized, _angle_forms(spec, command.angle_deg)
        ):
            errors.append(f"c{index}:angle:{command.angle_deg}")
        if command.magnitude and not _contains_any(
            normalized, _degree_forms(spec, command.magnitude)
        ):
            errors.append(f"c{index}:magnitude:{command.magnitude}")
        for mod in command.mods:
            if not _contains_any(normalized, _mod_forms(spec, mod)):
                errors.append(f"c{index}:mod:{mod}")
        if command.condition not in (None, "none") and not _contains_any(
            normalized, _condition_forms(spec, command)
        ):
            errors.append(f"c{index}:condition:{command.condition}")
        if command.heading and not _contains_any(
            normalized, _heading_forms(spec, command.heading)
        ):
            errors.append(f"c{index}:heading:{command.heading}")

    return errors


def schema_errors(
    spec: spec_module.Spec,
    structure: realize_module.Structure,
    intent: str,
    prev: str | None,
) -> list[str]:
    """Validación estricta contra `contract.json`."""
    errors: list[str] = []
    if intent not in realize_module.INTENTS:
        errors.append(f"intent:{intent}")
        return errors

    if intent != "COMMAND":
        if structure.n_cmds != 0 or structure.commands:
            errors.append("intent-sin-comandos")
        if structure.relation is not None:
            errors.append("relacion-sin-comandos")
        return errors

    if not 1 <= structure.n_cmds <= 3:
        errors.append(f"n_cmds:{structure.n_cmds}")
    if len(structure.commands) != structure.n_cmds:
        errors.append("n_cmds-desalineado")
    if structure.n_cmds == 1 and prev is None and structure.relation is not None:
        errors.append("relacion-con-un-comando")
    if structure.n_cmds > 1 and structure.relation not in realize_module.RELATIONS:
        errors.append(f"relacion:{structure.relation}")

    for index, command in enumerate(structure.commands):
        skill = spec.skills.get(command.skill)
        if skill is None:
            errors.append(f"c{index}:skill:{command.skill}")
            continue
        if (
            command.place is not None
            and command.place != UNKNOWN_PLACE
            and command.place not in {place.name for place in spec.places}
        ):
            errors.append(f"c{index}:place-desconocido:{command.place}")
        if command.places and len(command.places) > 3:
            errors.append(f"c{index}:places:{len(command.places)}")
        if command.place and command.places:
            errors.append(f"c{index}:place-y-places")
        for mod in command.mods:
            if mod not in skill.mods:
                errors.append(f"c{index}:mod:{mod}")
        if (
            command.condition not in (None, "none")
            and command.condition not in skill.conditions
        ):
            errors.append(f"c{index}:condition:{command.condition}")
        if command.distance_m is not None:
            bounds = skill.params.get("distance_m")
            if not bounds or not (float(bounds["min"]) <= command.distance_m <= float(bounds["max"])):
                errors.append(f"c{index}:distance-fuera-de-rango:{command.distance_m}")
        if command.standoff_m is not None:
            bounds = skill.params.get("standoff_m")
            if not bounds or not (float(bounds["min"]) <= command.standoff_m <= float(bounds["max"])):
                errors.append(f"c{index}:standoff-fuera-de-rango:{command.standoff_m}")
        if command.angle_deg is not None and not -180.0 <= command.angle_deg <= 180.0:
            errors.append(f"c{index}:angle-fuera-de-rango:{command.angle_deg}")
        if command.repetitions is not None and not 1 <= command.repetitions <= 5:
            errors.append(f"c{index}:repetitions:{command.repetitions}")
        if (
            command.skill == "MOVE_DISTANCE"
            and command.distance_m is not None
            and command.direction not in ("forward", "backward")
        ):
            errors.append(f"c{index}:direction:{command.direction}")
        if command.skill == "ROTATE" and command.angle_deg is None and command.magnitude is None:
            errors.append(f"c{index}:rotate-sin-parametro")

    return errors


def validate(
    spec: spec_module.Spec,
    structure: realize_module.Structure,
    intent: str,
    text: str,
    prev: str | None = None,
    source: str = "grammar",
) -> list[str]:
    """Errores de una fila. Lista vacía significa que pasa el oráculo."""
    errors = schema_errors(spec, structure, intent, prev)
    tokens = _norm(text).split()
    if not tokens:
        errors.append("texto-vacio")
    if len(tokens) > spec.limits["max_tokens"]:
        errors.append(f"tokens:{len(tokens)}")
    if prev and len(_norm(prev).split()) + len(tokens) + 1 > spec.limits["max_tokens"]:
        errors.append("tokens-con-prev")
    if source == "grammar" and intent == "COMMAND":
        errors.extend(evidence_errors(spec, structure, text))
    return errors


__all__ = ["UNKNOWN_PLACE", "evidence_errors", "schema_errors", "skill_verb_forms", "validate"]
