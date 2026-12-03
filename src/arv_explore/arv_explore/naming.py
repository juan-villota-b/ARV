"""Turn user room labels into an ARV site and a CORTEX place vocabulary.

The GUI produces :class:`RoomLabel` objects; this module owns the contract with
both halves of the project:

* ``sites/site_<house>.yaml`` — ARV resolves a waypoint name to a pose;
* ``cortex/configs/site_<house>.json`` — CORTEX resolves the words the user
  typed to the same ``id``, so a room named "baño 2" survives without
  retraining the model.

The canonical ``id`` is a stable ASCII key (``bano_2``, ``habitacion_1``), while
aliases keep the human spelling plus the synonyms a person actually says
(``baño 2``, ``bano 2``, ``aseo 2``, ``el baño 2``). Generic aliases ("baño")
are only exported when the house has exactly one room with that stem; otherwise
they would be ambiguous and CORTEX could pick the wrong room.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from arv_core.site import normalize_name

DEFAULT_TOLERANCE = {"xy": 0.30, "yaw": 0.35}
HOME_ALIASES = ("home", "inicio", "origen", "base", "casa", "punto inicial")


class NamingError(ValueError):
    """The labels cannot be exported without ambiguity."""


@dataclass(frozen=True)
class RoomLabel:
    """One place marked by the user on the map."""

    name: str
    x: float
    y: float
    yaw: float = 0.0
    aliases: tuple[str, ...] = ()

    @property
    def pose(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.yaw)


@dataclass
class LabelSet:
    house: str
    map_yaml: str
    rooms: list[RoomLabel] = field(default_factory=list)
    start: tuple[float, float, float] = (0.0, 0.0, 0.0)
    start_world: tuple[float, float, float] | None = None

    def sorted_rooms(self) -> list[RoomLabel]:
        return list(self.rooms)


# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------

# canonical stem, synonyms (normalized with normalize_name)
_STEMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "bano",
        ("bano", "banio", "aseo", "wc", "servicio", "bathroom", "toilette"),
    ),
    (
        "dormitorio",
        (
            "dormitorio",
            "habitacion",
            "hab",
            "cuarto",
            "pieza",
            "bedroom",
            "recamara",
        ),
    ),
    ("cocina", ("cocina", "kitchen", "cocina comedor")),
    (
        "sala_comedor",
        (
            "sala",
            "sala de estar",
            "living",
            "living room",
            "sala comedor",
            "sala-comedor",
        ),
    ),
    ("comedor", ("comedor", "dining room")),
    ("pasillo", ("corredor", "pasillo", "hall", "corridor")),
    ("entrada", ("entrada", "recibidor", "foyer")),
    ("patio", ("patio", "jardin", "balcon", "terraza", "balcony", "garden")),
    ("oficina", ("oficina", "estudio", "despacho", "office")),
    (
        "deposito",
        ("deposito", "almacen", "bodega", "cuarto de herramientas", "storage"),
    ),
    ("lavanderia", ("lavanderia", "laundry", "cuarto de lavado")),
    ("garaje", ("garaje", "garage", "cochera")),
)

# Aliases whose spelling differs from the stem key but is common in Spanish.
_SPELLING: dict[str, tuple[str, ...]] = {
    "bano": ("baño", "bano"),
    "dormitorio": ("habitación", "habitacion", "dormitorio", "cuarto"),
    "cocina": ("cocina",),
    "sala_comedor": ("sala", "sala de estar", "sala comedor", "living"),
    "comedor": ("comedor",),
    "pasillo": ("corredor", "pasillo", "hall"),
    "entrada": ("entrada", "recibidor"),
    "patio": ("patio", "jardín", "jardin", "balcón", "balcon", "terraza"),
    "oficina": ("oficina", "estudio", "despacho"),
    "deposito": ("depósito", "deposito", "almacén", "almacen", "bodega"),
    "lavanderia": ("lavandería", "lavanderia", "cuarto de lavado"),
    "garaje": ("garaje", "garage", "cochera"),
}

# Rooms that a house numbers even when the user types the bare name. Existing
# ARV sites use bano_1, dormitorio_1 and pasillo_1; keeping that convention
# makes the generated site compatible with them.
_NUMBERED_DEFAULT = {"bano", "dormitorio", "pasillo"}

_NUMBER = re.compile(r"^(?P<stem>.*?)\s*(?P<number>\d{1,2})$")


def _ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", _ascii(str(text)).casefold()).strip("_")
    return cleaned or "lugar"


def _split_stem(name: str) -> tuple[str, str, str | None]:
    """Return (canonical stem, ascii hint, number) for a human room name."""
    normalized = normalize_name(name)
    match = _NUMBER.match(normalized)
    number = None
    stem_text = normalized
    if match:
        stem_text = match.group("stem").strip()
        number = match.group("number")
    for canonical, synonyms in _STEMS:
        if stem_text in synonyms:
            return canonical, stem_text, number
    return "", stem_text, number


def canonical_id(name: str) -> str:
    """Stable ASCII waypoint key for a human name.

    ``hab 1`` -> ``dormitorio_1``, ``baño`` -> ``bano_1`` and
    ``corredor`` -> ``pasillo_1`` because that is the naming already used by
    the three house sites. A bare ``baño 2`` without ``baño 1`` is rejected by
    :func:`validate`; it never falls back to the only bathroom.
    """
    stem, hint, number = _split_stem(name)
    if number is None and stem in _NUMBERED_DEFAULT:
        number = "1"
    base = stem or slugify(hint)
    return f"{base}_{number}" if number else base


_FEMININE = {"cocina", "sala_comedor", "lavanderia", "oficina", "entrada", "terraza"}


def _article(canonical: str) -> str:
    return "la" if canonical in _FEMININE else "el"


def _article_alias(name: str, canonical: str) -> list[str]:
    stripped = " ".join(str(name).split())
    if not stripped:
        return []
    lower = stripped.casefold()
    if not lower.startswith(("el ", "la ", "los ", "las ", "the ")):
        stripped = f"{_article(canonical)} {stripped}"
    return [stripped]


def _aliases_for_stem(
    canonical: str,
    name: str,
    number: str | None,
    *,
    generic: bool,
) -> list[str]:
    """Aliases for one name, optionally including the unnumbered synonyms."""
    aliases: list[str] = [
        canonical_id(name),
        " ".join(str(name).split()),
    ]
    if _ascii(name) != name:
        aliases.append(_ascii(name))
    aliases.extend(_article_alias(name, canonical))

    if canonical:
        synonyms = dict(_STEMS).get(canonical, ())
        spellings = list(
            dict.fromkeys(
                (canonical, *_SPELLING.get(canonical, ()), *synonyms)
            )
        )
    else:
        spellings = []
    if number:
        for spelling in spellings:
            aliases.append(f"{spelling} {number}")
            aliases.append(f"{spelling}{number}")
    elif canonical in _NUMBERED_DEFAULT:
        aliases.extend(spellings)
        for spelling in spellings:
            aliases.append(f"{spelling} 1")
            aliases.append(f"{spelling}1")
        articles = dict.fromkeys((canonical, *_SPELLING.get(canonical, ())))
        for spelling in articles:
            aliases.append(f"{_article(canonical)} {spelling}")
    elif generic:
        aliases.extend(spellings)
        # Spanish article only for Spanish spellings, never for "la kitchen".
        articles = dict.fromkeys((canonical, *_SPELLING.get(canonical, ())))
        for spelling in articles:
            aliases.append(f"{_article(canonical)} {spelling}")
    return aliases


def _dedupe_aliases(aliases: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for alias in aliases:
        cleaned = " ".join(str(alias).split())
        key = " ".join(cleaned.casefold().split())
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def room_aliases(room: RoomLabel, rooms: Iterable[RoomLabel]) -> list[str]:
    """All aliases for ``room``, honoring uniqueness of generic stems."""
    stem, _hint, number = _split_stem(room.name)
    siblings = [
        other for other in rooms if other is not room and _split_stem(other.name)[0] == stem
    ]
    generic = bool(stem) and not number and not siblings
    aliases = _aliases_for_stem(stem, room.name, number, generic=generic)
    # If a single numbered room exists, its generic stem ("baño") may still be
    # the way a person refers to it only when there is no unnumbered sibling.
    if stem and number and not siblings:
        for spelling in _SPELLING.get(stem, ()):
            aliases.append(spelling)
            aliases.append(f"{_article(stem)} {spelling}")
    aliases.extend(room.aliases)
    return _dedupe_aliases(aliases)


# ---------------------------------------------------------------------------
# Validation and serialization
# ---------------------------------------------------------------------------


def validate(labels: LabelSet) -> None:
    if not labels.house.strip():
        raise NamingError("house is empty")
    if not labels.rooms:
        raise NamingError("there are no labelled rooms")
    ids: dict[str, str] = {}
    alias_owner: dict[str, str] = {}
    for room in labels.rooms:
        if not room.name.strip():
            raise NamingError("a room has an empty name")
        if not all(math.isfinite(value) for value in room.pose):
            raise NamingError(f"room {room.name!r} has a non-finite pose")
        identifier = canonical_id(room.name)
        if identifier in ids:
            raise NamingError(
                f"rooms {ids[identifier]!r} and {room.name!r} share the id {identifier!r}; "
                "add a number to tell them apart"
            )
        ids[identifier] = room.name
        for alias in room_aliases(room, labels.rooms):
            key = normalize_name(alias)
            owner = alias_owner.get(key)
            if owner is not None and owner != room.name:
                raise NamingError(
                    f"alias {alias!r} belongs to both {owner!r} and {room.name!r}"
                )
            alias_owner[key] = room.name
    # A numbered room must have its lower numbers. "baño 2" alone is a typo
    # or a room outside the mapped house; it must never fall back to baño 1.
    numbered: dict[str, list[int]] = {}
    for room in labels.rooms:
        stem, _hint, _number = _split_stem(room.name)
        if stem not in _NUMBERED_DEFAULT:
            continue
        identifier = canonical_id(room.name)
        suffix = identifier.rsplit("_", 1)[-1]
        if suffix.isdigit():
            numbered.setdefault(stem, []).append(int(suffix))
    for stem, numbers in numbered.items():
        highest = max(numbers)
        missing = [number for number in range(1, highest + 1) if number not in numbers]
        if missing:
            raise NamingError(
                f"{stem} {missing[0]} is missing: a house cannot have {stem} {highest} "
                f"without {stem} {missing[0]}"
            )

    # "home" is added by the exporter: it must not collide with a user label.
    for key in HOME_ALIASES:
        owner = alias_owner.get(normalize_name(key))
        if owner is not None:
            raise NamingError(
                f"the alias {key!r} is reserved for the home waypoint; rename {owner!r}"
            )


def site_dict(
    labels: LabelSet,
    *,
    map_path: str | Path | None = None,
    start: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """ARV site dictionary (the same shape as ``sites/site_*.yaml``)."""
    validate(labels)
    waypoints: dict[str, Any] = {
        "home": {
            "pose": list(start or labels.start),
            "tolerance": dict(DEFAULT_TOLERANCE),
            "aliases": list(HOME_ALIASES),
        }
    }
    for room in labels.rooms:
        waypoints[canonical_id(room.name)] = {
            "pose": [round(room.x, 3), round(room.y, 3), round(room.yaw, 3)],
            "tolerance": dict(DEFAULT_TOLERANCE),
            "aliases": room_aliases(room, labels.rooms),
        }
    data: dict[str, Any] = {
        "name": labels.house,
        "description": (
            "Sitio generado por tools/label_rooms.py desde el mapa explorado; "
            "los nombres son los que puso el usuario."
        ),
        "frame": "map",
        "start_map": [round(value, 3) for value in (start or labels.start)],
        "waypoints": waypoints,
    }
    if labels.start_world is not None:
        data["start_world"] = [round(value, 3) for value in labels.start_world]
    if map_path is not None:
        data["map"] = str(map_path)
    return data


def cortex_dict_from_site(site: dict[str, Any]) -> dict[str, Any]:
    """CORTEX vocabulary from a site dictionary.

    This is the single implementation used by ``tools/site_to_cortex.py`` and
    by the labeler: both halves always see the same ids and aliases, including
    ``home`` and the underscore spelling (``bano_1``) that a person may type.
    """
    places = []
    for name, entry in (site.get("waypoints") or {}).items():
        aliases = [str(alias) for alias in (entry.get("aliases") or ())]
        seen: set[str] = set()
        unique = []
        for alias in aliases:
            key = " ".join(alias.casefold().split())
            if key and key not in seen:
                seen.add(key)
                unique.append(alias)
        # Older sites do not list the underscore/spaced id; add it only when
        # missing, without reordering the aliases the site author chose.
        for fallback in (str(name), str(name).replace("_", " ")):
            key = " ".join(fallback.casefold().split())
            if key and key not in seen:
                seen.add(key)
                unique.append(fallback)
        places.append({"id": str(name), "aliases": unique})
    return {
        "description": (
            "Generado por tools/site_to_cortex.py desde los nombres del sitio; "
            "CORTEX los resuelve sin reentrenar."
        ),
        "places": places,
    }


def cortex_dict(labels: LabelSet) -> dict[str, Any]:
    """CORTEX place vocabulary for the same rooms and aliases."""
    return cortex_dict_from_site(site_dict(labels))


def _relative_map(site_path: Path, map_path: Path) -> str:
    try:
        return map_path.resolve().relative_to(site_path.parent.resolve()).as_posix()
    except ValueError:
        return str(map_path.resolve())


def save_site(
    labels: LabelSet,
    *,
    site_path: str | Path,
    map_path: str | Path | None = None,
) -> Path:
    """Write only the ARV site; the CORTEX export is a separate shared tool."""
    validate(labels)
    site_path = Path(site_path)
    map_path = Path(map_path) if map_path is not None else Path(labels.map_yaml)
    site_path.parent.mkdir(parents=True, exist_ok=True)
    data = site_dict(labels, map_path=_relative_map(site_path, map_path))
    site_path.write_text(
        yaml.safe_dump(
            data,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        ),
        encoding="utf-8",
    )
    return site_path


def save(
    labels: LabelSet,
    *,
    site_path: str | Path,
    cortex_path: str | Path,
    map_path: str | Path | None = None,
) -> tuple[Path, Path]:
    """Write the ARV site and the CORTEX vocabulary (same shared builder)."""
    site_path = save_site(labels, site_path=site_path, map_path=map_path)
    cortex_path = Path(cortex_path)
    cortex_path.parent.mkdir(parents=True, exist_ok=True)
    cortex_path.write_text(
        json.dumps(cortex_dict(labels), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return site_path, cortex_path

# ---------------------------------------------------------------------------
# JSON round trip (GUI project file and headless mode)
# ---------------------------------------------------------------------------


def labels_from_dict(data: dict[str, Any]) -> LabelSet:
    rooms = []
    for entry in data.get("rooms") or []:
        rooms.append(
            RoomLabel(
                name=str(entry["name"]),
                x=float(entry.get("x", entry.get("pose", [0, 0])[0])),
                y=float(entry.get("y", entry.get("pose", [0, 0])[1])),
                yaw=float(entry.get("yaw", 0.0)),
                aliases=tuple(str(alias) for alias in entry.get("aliases") or ()),
            )
        )
    start = tuple(float(value) for value in (data.get("start") or (0.0, 0.0, 0.0)))
    raw_world = data.get("start_world")
    start_world = (
        tuple(float(value) for value in raw_world)
        if isinstance(raw_world, (list, tuple)) and len(raw_world) >= 2
        else None
    )
    return LabelSet(
        house=str(data.get("house", "")),
        map_yaml=str(data.get("map", "")),
        rooms=rooms,
        start=start,  # type: ignore[arg-type]
        start_world=start_world,  # type: ignore[arg-type]
    )


def labels_to_dict(labels: LabelSet) -> dict[str, Any]:
    return {
        "house": labels.house,
        "map": labels.map_yaml,
        "start": list(labels.start),
        **({"start_world": list(labels.start_world)} if labels.start_world else {}),
        "rooms": [
            {
                "name": room.name,
                "x": round(room.x, 3),
                "y": round(room.y, 3),
                "yaw": round(room.yaw, 3),
                **({"aliases": list(room.aliases)} if room.aliases else {}),
            }
            for room in labels.rooms
        ],
    }


def load_labels(path: str | Path) -> LabelSet:
    return labels_from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def save_labels(labels: LabelSet, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(labels_to_dict(labels), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path
