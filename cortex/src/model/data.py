"""Datos del modelo v2: cláusulas, caracteres y etiquetas por comando.

Dos cambios respecto de v1:

1. La entrada ya no es una sola ventana de 32 tokens. Cada fila se parte en hasta
   tres cláusulas y cada una se codifica por separado. El comando i lee solo su
   cláusula, así que el lugar de la cocina no puede terminar en el comando del
   baño.
2. Cada token lleva, además de su índice de palabra, los índices de sus
   caracteres. Una palabra que no está en el vocabulario deja de ser `<unk>`
   puro: sus caracteres la acercan a la palabra correcta.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import torch
from torch import Tensor

SRC = Path(__file__).resolve().parents[1]
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from corpus import spec as spec_module  # noqa: E402
from lemmas import resolve  # noqa: E402
from text import PAD, SEQ_LEN, TURN, UNK, tokenize  # noqa: E402

IGNORE = -100
N_SLOTS = 3
N_CLAUSES = 3
CHAR_LEN = 16
CHAR_PAD = 0
CHAR_UNK = 1

SKILLS = (
    "MOVE_DISTANCE", "ROTATE", "GOTO", "APPROACH", "RETREAT", "MOVE_UNTIL",
    "TURN_UNTIL", "PATROL", "RETURN_HOME", "PAUSE", "RESUME", "STOP", "STATUS",
)
CONDITIONS = ("none", "until_obstacle", "until_place", "until_heading")
MAGNITUDES = ("none", "barely", "little", "half", "plenty", "all")
DISTANCES = (None, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0)
STANDOFFS = (None, 0.5, 1.0, 1.5, 2.0)
ANGLES = (None, 45.0, 90.0, 180.0, -45.0, -90.0, -180.0)
TARGETS = ("none", "obstacle", "wall")
HEADINGS = ("none", "north", "south", "east", "west")
REPETITIONS = (None, 1, 2, 3, 4, 5)
RELATIONS = ("sequence", "alternative", "conditional")
INTENTS = ("COMMAND", "UNDERSPECIFIED", "REJECTED", "OUT_OF_SCOPE")
DIRECTIONS = ("forward", "backward")
MODS = ("slow", "fast", "careful", "avoid", "repeat", "invert")

SLOT_FIELDS = (
    "skill", "place", "place2", "place3", "condition", "magnitude",
    "distance", "angle", "direction", "standoff", "target", "heading",
    "repetitions",
)

_PLACE_NAMES: tuple[str, ...] = ()


@dataclass
class Batch:
    tokens: Tensor
    chars: Tensor
    clause_mask: Tensor
    intent: Tensor
    n_cmds: Tensor
    relation: Tensor
    slots: dict[str, Tensor]
    mods: Tensor
    mods_mask: Tensor


def load_rows(path: Path, splits: tuple[str, ...] | None = None) -> list[dict]:
    wanted = set(splits) if splits else None
    rows: list[dict] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if wanted is None or row["split"] in wanted:
                rows.append(row)
    return rows


def set_places(spec: spec_module.Spec) -> None:
    global _PLACE_NAMES
    _PLACE_NAMES = tuple(place.name for place in spec.places)


def place_names() -> tuple[str, ...]:
    return _PLACE_NAMES


def all_tokens(row: dict) -> list[str]:
    tokens = tokenize(row["text"])
    if row.get("prev"):
        tokens = [*tokenize(row["prev"]), TURN, *tokens]
    return tokens


def build_char_vocab(rows: list[dict]) -> list[str]:
    chars: set[str] = set()
    for row in rows:
        for token in all_tokens(row):
            if token in {TURN, UNK, PAD}:
                continue
            chars.update(token[:CHAR_LEN])
    chars.update("abcdefghijklmnopqrstuvwxyzáéíóúñ0123456789%")
    return [PAD, UNK, *sorted(chars)]


def build_vocab(rows: list[dict], spec: spec_module.Spec, coverage: float = 0.9995) -> list[str]:
    """Vocabulario de palabras; las formas del léxico siempre entran."""
    set_places(spec)
    counts: Counter[str] = Counter()
    for row in rows:
        counts.update(all_tokens(row))
    total = sum(counts.values())
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    mandatory = {TURN, UNK, PAD, "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "%"}
    for table in spec.classes.values():
        for forms in table.values():
            for form in forms:
                mandatory.update(tokenize(form))
    for table in spec.modifiers.values():
        for forms in table.values():
            for form in forms:
                mandatory.update(tokenize(form))
    for place in spec.places:
        for form in place.forms:
            mandatory.update(tokenize(form))
    for values in spec.quantities.values():
        for item in values:
            mandatory.update(tokenize(str(item["text"])))

    selected: set[str] = set(mandatory)
    accumulated = sum(counts.get(word, 0) for word in selected)
    for word, count in ordered:
        if word in selected:
            continue
        selected.add(word)
        accumulated += count
        if accumulated / total >= coverage:
            break

    selected -= {UNK, PAD, TURN}
    return [UNK, PAD, TURN, *sorted(selected)]


def clauses_of(row: dict) -> list[str]:
    """Cláusulas de la fila.

    Las filas que no son órdenes (rechazo, fuera de alcance) también necesitan
    que el codificador vea su texto: la cabeza de intención decide con él. Por
    eso se devuelve una cláusula con la frase completa; la etiqueta `n_cmds`
    sigue siendo 0 y las cabezas por comando quedan enmascaradas.
    """
    clauses = [str(clause) for clause in (row.get("clauses") or []) if str(clause).strip()]
    return clauses or [row["text"]]


def _context_for(row: dict, clauses: list[str], index: int) -> str:
    if index == 0:
        return row.get("prev") or ""
    if 0 < index <= len(clauses):
        return clauses[index - 1]
    return ""


def _encode_chars(token: str, char_index: dict[str, int]) -> list[int]:
    if token == PAD:
        return [CHAR_PAD] * CHAR_LEN
    if token in {TURN, UNK}:
        return [CHAR_UNK] * CHAR_LEN
    ids = [char_index.get(char, CHAR_UNK) for char in token[:CHAR_LEN]]
    return ids + [CHAR_PAD] * (CHAR_LEN - len(ids))


def _encode_clause(
    clause: str,
    context: str,
    vocab_index: dict[str, int],
    char_index: dict[str, int],
) -> tuple[list[int], list[list[int]]]:
    tokens = tokenize(clause)
    if context:
        tokens = [*tokenize(context), TURN, *tokens]
    tokens = tokens[-SEQ_LEN:]
    padded = [PAD] * (SEQ_LEN - len(tokens)) + tokens
    token_ids = [resolve(token, vocab_index, 0) for token in padded]
    char_ids = [_encode_chars(token, char_index) for token in padded]
    return token_ids, char_ids


def encode_row(
    row: dict,
    vocab_index: dict[str, int],
    char_index: dict[str, int],
) -> tuple[list[list[int]], list[list[list[int]]], list[float]]:
    clauses = clauses_of(row)
    tokens: list[list[int]] = []
    chars: list[list[list[int]]] = []
    mask: list[float] = []
    for index in range(N_CLAUSES):
        if index < len(clauses):
            clause = clauses[index]
            token_ids, char_ids = _encode_clause(
                clause, _context_for(row, clauses, index), vocab_index, char_index
            )
            mask.append(1.0)
        else:
            token_ids, char_ids = _encode_clause("", "", vocab_index, char_index)
            mask.append(0.0)
        tokens.append(token_ids)
        chars.append(char_ids)
    return tokens, chars, mask


def _extra_place_index(place: str) -> int:
    if place == "__unknown__":
        return len(_PLACE_NAMES) + 1
    return _PLACE_NAMES.index(place) + 1


def _float_index(values: tuple, value: float | None) -> int:
    if value is None:
        return 0
    for index, candidate in enumerate(values):
        if candidate is not None and abs(float(candidate) - float(value)) < 1e-9:
            return index
    raise ValueError(f"valor fuera de la tabla: {value}")


def _optional_float_index(values: tuple, value: float | None) -> int:
    """Valor de cabeza o IGNORE si el valor no está en la tabla.

    El corpus v4 incluye decimales, ángulos y standoffs que no están en la tabla
    cerrada de las cabezas. La cabeza no debe aprender un valor equivocado: se
    enmascara y el parser de superficie del decode emite el valor exacto.
    """
    try:
        return _float_index(values, value)
    except ValueError:
        return IGNORE


def encode_labels(row: dict, spec: spec_module.Spec) -> dict:
    intent = INTENTS.index(row["intent"])
    structure = row["structure"]
    commands = structure["commands"]
    clauses = clauses_of(row)
    n_cmds = len(clauses) if row["intent"] == "COMMAND" else 0

    slots: dict[str, list[int]] = {name: [IGNORE] * N_SLOTS for name in SLOT_FIELDS}
    mods = [[0.0] * len(MODS) for _ in range(N_SLOTS)]
    mods_mask = [0.0] * N_SLOTS

    for index, command in enumerate(commands[:N_SLOTS]):
        skill = command["skill"]
        slots["skill"][index] = SKILLS.index(skill)
        condition = command.get("condition") or "none"
        slots["condition"][index] = CONDITIONS.index(condition) if condition != "none" else 0
        if skill == "PATROL":
            route = list(command.get("places") or ())
            if command.get("place"):
                route.insert(0, command["place"])
            if route:
                slots["place"][index] = _PLACE_NAMES.index(route[0])
            slots["place2"][index] = _extra_place_index(route[1]) if len(route) >= 2 else 0
            slots["place3"][index] = _extra_place_index(route[2]) if len(route) >= 3 else 0
            slots["repetitions"][index] = REPETITIONS.index(int(command.get("repetitions") or 1))
        elif spec.skills[skill].accepts_place or condition == "until_place":
            place = command.get("place")
            if place is not None:
                slots["place"][index] = (
                    len(_PLACE_NAMES) if place == "__unknown__" else _PLACE_NAMES.index(place)
                )
        if spec.skills[skill].accepts_magnitude:
            magnitude = command.get("magnitude")
            slots["magnitude"][index] = MAGNITUDES.index(magnitude) if magnitude else 0
        if skill in ("MOVE_DISTANCE", "RETREAT"):
            distance = command.get("distance_m")
            slots["distance"][index] = _optional_float_index(DISTANCES, distance)
            if skill == "MOVE_DISTANCE" and distance is not None:
                slots["direction"][index] = DIRECTIONS.index(command["direction"])
        if skill == "ROTATE":
            angle = command.get("angle_deg")
            slots["angle"][index] = _optional_float_index(ANGLES, angle)
        if skill == "APPROACH":
            standoff = command.get("standoff_m")
            slots["standoff"][index] = _optional_float_index(STANDOFFS, standoff)
        if skill == "MOVE_UNTIL" and condition == "until_obstacle":
            slots["target"][index] = TARGETS.index(command.get("target") or "none")
        if skill == "TURN_UNTIL" and condition == "until_heading":
            slots["heading"][index] = HEADINGS.index(command.get("heading") or "none")
        for mod in command.get("mods") or ():
            mods[index][MODS.index(mod)] = 1.0
        mods_mask[index] = 1.0

    relation = IGNORE
    if structure.get("relation") is not None:
        relation = RELATIONS.index(structure["relation"])

    return {
        "intent": intent,
        "n_cmds": n_cmds,
        "relation": relation,
        "slots": slots,
        "mods": mods,
        "mods_mask": mods_mask,
    }


def tensorize(
    rows: list[dict],
    vocab_index: dict[str, int],
    char_index: dict[str, int],
    spec: spec_module.Spec,
    label_rows: list[dict] | None = None,
) -> tuple[Batch, list[dict]]:
    set_places(spec)
    encoded = [encode_row(row, vocab_index, char_index) for row in rows]
    token_tensor = torch.tensor(
        [item[0] for item in encoded], dtype=torch.long
    ).reshape(len(rows), N_CLAUSES, SEQ_LEN)
    char_tensor = torch.tensor(
        [item[1] for item in encoded], dtype=torch.long
    ).reshape(len(rows), N_CLAUSES, SEQ_LEN, CHAR_LEN)
    clause_mask = torch.tensor([item[2] for item in encoded], dtype=torch.float32)
    labels = [encode_labels(row, spec) for row in (label_rows or rows)]

    slots = {
        name: torch.tensor([label["slots"][name] for label in labels], dtype=torch.long)
        for name in SLOT_FIELDS
    }
    return (
        Batch(
            tokens=token_tensor,
            chars=char_tensor,
            clause_mask=clause_mask,
            intent=torch.tensor([label["intent"] for label in labels], dtype=torch.long),
            n_cmds=torch.tensor([label["n_cmds"] for label in labels], dtype=torch.long),
            relation=torch.tensor([label["relation"] for label in labels], dtype=torch.long),
            slots=slots,
            mods=torch.tensor([label["mods"] for label in labels], dtype=torch.float32),
            mods_mask=torch.tensor([label["mods_mask"] for label in labels], dtype=torch.float32),
        ),
        rows,
    )


def save_vocab(vocab: list[str], path: Path) -> None:
    path.write_text(json.dumps(vocab, ensure_ascii=False) + "\n", encoding="utf-8")


def load_vocab(path: Path) -> list[str]:
    return json.loads(path.read_text(encoding="utf-8"))


def vocab_index_of(vocab: list[str]) -> dict[str, int]:
    return {word: index for index, word in enumerate(vocab)}


__all__ = [
    "ANGLES",
    "CHAR_LEN",
    "CHAR_PAD",
    "CHAR_UNK",
    "CONDITIONS",
    "DIRECTIONS",
    "DISTANCES",
    "HEADINGS",
    "IGNORE",
    "INTENTS",
    "MAGNITUDES",
    "MODS",
    "N_CLAUSES",
    "N_SLOTS",
    "RELATIONS",
    "REPETITIONS",
    "SKILLS",
    "SLOT_FIELDS",
    "STANDOFFS",
    "TARGETS",
    "Batch",
    "all_tokens",
    "build_char_vocab",
    "build_vocab",
    "clauses_of",
    "encode_labels",
    "encode_row",
    "load_rows",
    "load_vocab",
    "place_names",
    "save_vocab",
    "set_places",
    "tensorize",
    "vocab_index_of",
]
