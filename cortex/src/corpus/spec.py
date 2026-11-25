"""Carga y validación de la especificación de estructuras.

`data/spec/` es la fuente de verdad del generador y del oráculo: declara qué
habilidades existen, qué acepta cada una, con qué palabras se realizan y qué
cantidades son válidas. Este módulo no genera nada; solo carga, valida y mide el
espacio. Generar es responsabilidad de `corpus.grammar`.

La validación es estricta a propósito. Un error en la especificación se propaga
a 20 000 filas de corpus y no se nota hasta que el modelo aprende algo raro.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SPEC_DIR = ROOT / "data" / "spec"

# El módulo se importa como `corpus.spec` (tests, con `src` en el path) y se
# ejecuta como `src.corpus.spec` (CLI, con la raíz en el path). En el segundo
# caso `corpus` no existe como paquete; se agrega `src` para que el import del
# enumerador funcione igual en los dos caminos.
_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

CONDITIONS = ("none", "until_obstacle", "until_place", "until_heading")

# Clases que no viven en el léxico: se resuelven contra `places` y `quantities`.
# El validador las excluye de la comprobación de clases y las trata aparte.
BUILTIN_SLOTS = frozenset({"PLACE", "QTY_DIST", "QTY_ANGLE", "QTY_REP", "DEGREE"})


@dataclass(frozen=True)
class Skill:
    name: str
    group: str
    params: dict[str, Any]
    accepts_place: bool
    accepts_magnitude: bool
    mods: tuple[str, ...]
    conditions: tuple[str, ...]
    patterns: tuple[tuple[str, ...], ...]

    def classes_used(self) -> set[str]:
        return {name for pattern in self.patterns for name in pattern}


@dataclass(frozen=True)
class Place:
    name: str
    forms: tuple[str, ...]


@dataclass(frozen=True)
class Spec:
    version: str
    registers: tuple[str, ...]
    skills: dict[str, Skill]
    groups: dict[str, str]
    classes: dict[str, dict[str, list[str]]]
    modifiers: dict[str, dict[str, list[str]]]
    places: tuple[Place, ...]
    quantities: dict[str, tuple[dict[str, Any], ...]]
    rejections: dict[str, dict[str, Any]]
    limits: dict[str, int]

    def class_forms(self, name: str, register: str) -> list[str]:
        """Formas de una clase para un registro, con vuelta a `neutral`."""
        table = self.classes[name]
        return table.get(register) or table["neutral"]

    def mod_forms(self, name: str, register: str) -> list[str]:
        table = self.modifiers[name]
        return table.get(register) or table["neutral"]


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load(spec_dir: Path | None = None) -> Spec:
    """Carga `skills.json` y `lexicon.json` y devuelve la especificación tipada."""
    directory = spec_dir or SPEC_DIR
    skills_raw = _read(directory / "skills.json")
    lexicon = _read(directory / "lexicon.json")

    skills: dict[str, Skill] = {}
    for name, entry in skills_raw["skills"].items():
        accepts = entry["accepts"]
        skills[name] = Skill(
            name=name,
            group=entry["group"],
            params=entry["params"],
            accepts_place=bool(accepts["place"]),
            accepts_magnitude=bool(accepts["magnitude"]),
            mods=tuple(accepts["mods"]),
            conditions=tuple(accepts["conditions"]),
            patterns=tuple(tuple(pattern) for pattern in entry["patterns"]),
        )

    places = tuple(
        Place(name=entry["name"], forms=tuple(entry["forms"])) for entry in lexicon["places"]
    )

    return Spec(
        version=skills_raw["version"],
        registers=tuple(lexicon["registers"]),
        skills=skills,
        groups=dict(skills_raw["groups"]),
        classes=lexicon["classes"],
        modifiers=lexicon["modifiers"],
        places=places,
        quantities={
            key: tuple(values) for key, values in lexicon["quantities"].items()
        },
        rejections=dict(skills_raw["rejections"]),
        limits=dict(skills_raw["limits"]),
    )


def validate(spec: Spec) -> list[str]:
    """Devuelve la lista de errores. Lista vacía significa especificación sana."""
    errors: list[str] = []

    for skill in spec.skills.values():
        used = skill.classes_used() - BUILTIN_SLOTS
        unknown = sorted(name for name in used if name not in spec.classes)
        if unknown:
            errors.append(f"{skill.name}: clases inexistentes en el léxico: {unknown}")

        unknown_mods = sorted(name for name in skill.mods if name not in spec.modifiers)
        if unknown_mods:
            errors.append(f"{skill.name}: modificadores inexistentes: {unknown_mods}")

        unknown_conditions = sorted(
            name for name in skill.conditions if name not in CONDITIONS
        )
        if unknown_conditions:
            errors.append(f"{skill.name}: condiciones inexistentes: {unknown_conditions}")

        if not skill.patterns:
            errors.append(f"{skill.name}: no declara ningún patrón")

        # Un lugar puede aparecer como destino (`accepts.place`) o como parte de
        # una condición ("hasta llegar a la cocina"). Las dos son válidas; lo que
        # no vale es un PLACE huérfano.
        uses_place = any("PLACE" in pattern for pattern in skill.patterns)
        place_via_condition = any(name.endswith("_place") for name in skill.conditions)
        if uses_place and not (skill.accepts_place or place_via_condition):
            errors.append(
                f"{skill.name}: usa PLACE sin aceptar lugar ni condición de lugar"
            )

        if skill.accepts_place and not uses_place:
            errors.append(f"{skill.name}: acepta lugar pero ningún patrón usa PLACE")

        if skill.accepts_magnitude and not any(
            "DEGREE" in pattern for pattern in skill.patterns
        ):
            errors.append(f"{skill.name}: acepta magnitud pero ningún patrón usa DEGREE")

        if not skill.group:
            errors.append(f"{skill.name}: no declara grupo")

    unknown_groups = sorted({skill.group for skill in spec.skills.values()} - set(spec.groups))
    if unknown_groups:
        errors.append(f"grupos no declarados: {unknown_groups}")

    for name, table in spec.classes.items():
        unknown_registers = sorted(set(table) - set(spec.registers))
        if unknown_registers:
            errors.append(f"clase {name}: registros no declarados: {unknown_registers}")
        if "neutral" not in table:
            errors.append(f"clase {name}: falta la variante neutral")
        # Una lista vacía por registro es legítima (POLITE en `terse`), pero la
        # clase tiene que tener al menos una forma en algún registro.
        if not any(table.values()):
            errors.append(f"clase {name}: no tiene ninguna forma")

    for name, table in spec.modifiers.items():
        if "neutral" not in table:
            errors.append(f"modificador {name}: falta la variante neutral")

    if not spec.places:
        errors.append("no hay lugares declarados")

    for place in spec.places:
        if not place.forms:
            errors.append(f"lugar {place.name}: sin formas")

    for key, values in spec.quantities.items():
        if not values:
            errors.append(f"cantidades {key}: lista vacía")
        for item in values:
            if "text" not in item:
                errors.append(f"cantidades {key}: falta `text` en {item}")

    limits = spec.limits
    if limits.get("max_commands", 0) < 1:
        errors.append("limits.max_commands debe ser >= 1")
    if limits.get("max_tokens", 0) < 8:
        errors.append("limits.max_tokens es demasiado chico")

    return errors


def space_size(spec: Spec, max_mods: int = 6) -> dict[str, int]:
    """Tamaño del espacio contado por el enumerador, no estimado por producto.

    El producto cartesiano de patrones por condiciones por modificadores cuenta
    combinaciones que ninguna realización puede producir (un patrón con cantidad
    concreta y magnitud a la vez, por ejemplo). La única cifra publicable es la
    que devuelve el mismo enumerador que genera el corpus.

    `realize` se importa dentro de la función porque ese módulo importa este al
    cargarse; hacerlo arriba crearía un ciclo.
    """
    from corpus import realize as realize_module

    structures = realize_module.enumerate_structures(spec, max_mods=max_mods)
    per_skill: dict[str, int] = {}
    for structure in structures:
        skill = structure.commands[0].skill
        per_skill[skill] = per_skill.get(skill, 0) + 1

    return {"total": len(structures), "per_skill": per_skill}


def main() -> None:
    spec = load()
    errors = validate(spec)
    if errors:
        print(f"{len(errors)} errores de especificación:")
        for error in errors:
            print(f"  - {error}")
        raise SystemExit(1)

    size = space_size(spec)
    print(f"especificación v{spec.version}: OK")
    print(f"  habilidades: {len(spec.skills)}")
    print(f"  lugares:     {len(spec.places)}")
    print(f"  registros:   {', '.join(spec.registers)}")
    print(f"  espacio:     {size['total']:,} estructuras válidas")
    for name, count in sorted(size["per_skill"].items(), key=lambda item: -item[1]):
        print(f"    {name:16s} {count:8,d}")


if __name__ == "__main__":
    main()
