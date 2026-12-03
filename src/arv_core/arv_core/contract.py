"""CORTEX contract validation (contract.json v1.1.0).

The contract is the ONLY coupling between CORTEX and ARV. Everything in this
module is pure Python: no ROS imports, so it is unit-testable on its own.
"""

from __future__ import annotations

from typing import Any

CONTRACT_VERSION = "1.1.0"
SUPPORTED_VERSIONS = ("1.0.0", "1.1.0")
MAX_COMMANDS = 3

STATUSES = ("accepted", "review", "rejected", "out_of_scope")
RELATIONS = ("sequence", "alternative", "conditional")

COMMAND_FIELDS = (
    "skill",
    "place",
    "places",
    "distance_m",
    "angle_deg",
    "direction",
    "standoff_m",
    "magnitude",
    "condition",
    "target",
    "heading",
    "repetitions",
    "mods",
    "conf",
    "turns",
)

# Parameter constraints copied from cortex/contract/contract.json.
SKILLS: dict[str, dict[str, Any]] = {
    "MOVE_DISTANCE": {
        "distance_m": (0.05, 5.0),
        "direction": ("forward", "backward"),
    },
    "ROTATE": {"angle_deg": (-180.0, 180.0)},
    "GOTO": {"place": "required"},
    "APPROACH": {"place": "required", "standoff_m": (0.2, 2.0)},
    "RETREAT": {"distance_m": (0.05, 1.0)},
    "MOVE_UNTIL": {"target": ("obstacle", "wall", "place")},
    "TURN_UNTIL": {"target": ("place", "heading")},
    "PATROL": {"places": "required"},
    "RETURN_HOME": {},
    "SPIN": {"turns": (0.5, 20.0)},
    "PAUSE": {},
    "RESUME": {},
    "STOP": {},
    "STATUS": {},
}

NAV_SKILLS = ("GOTO", "APPROACH", "RETURN_HOME", "PATROL")
MOTION_SKILLS = ("MOVE_DISTANCE", "ROTATE", "RETREAT", "MOVE_UNTIL", "TURN_UNTIL")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate(doc: Any) -> list[str]:
    """Return a list of human-readable schema errors (empty means valid)."""
    if not isinstance(doc, dict):
        return ["contract is not a JSON object"]

    errors: list[str] = []
    version = doc.get("contract_version")
    if version not in SUPPORTED_VERSIONS:
        errors.append(
            f"contract_version {version!r} not supported (expected one of {SUPPORTED_VERSIONS})"
        )

    status = doc.get("status")
    if status not in STATUSES:
        errors.append(f"status {status!r} not in {STATUSES}")

    commands = doc.get("commands")
    if not isinstance(commands, list):
        errors.append("commands must be a list")
        return errors

    if len(commands) > MAX_COMMANDS:
        errors.append(f"{len(commands)} commands exceed max {MAX_COMMANDS}")

    n_cmds = doc.get("n_cmds")
    if n_cmds is not None and n_cmds != len(commands):
        errors.append(f"n_cmds {n_cmds} != len(commands) {len(commands)}")

    relation = doc.get("relation")
    if relation is not None and relation not in RELATIONS:
        errors.append(f"relation {relation!r} not in {RELATIONS}")

    if status in ("rejected", "out_of_scope") and commands:
        errors.append(f"status {status} must not carry executable commands")
    # ``review`` with zero commands is CORTEX's abstention / clarification
    # result. It is valid and simply not executable; only ``accepted`` promises
    # at least one command.
    if status == "accepted" and not commands:
        errors.append(f"status {status} requires at least one command")

    for index, command in enumerate(commands):
        errors.extend(_validate_command(index, command))

    return errors


def _validate_command(index: int, command: Any) -> list[str]:
    if not isinstance(command, dict):
        return [f"command[{index}] is not an object"]

    errors: list[str] = []
    skill = command.get("skill")
    if skill not in SKILLS:
        errors.append(f"command[{index}] skill {skill!r} not in catalog")
        return errors

    conf = command.get("conf")
    if conf is not None and not (_is_number(conf) and 0.0 <= float(conf) <= 1.0):
        errors.append(f"command[{index}] conf {conf!r} outside [0, 1]")

    mods = command.get("mods", [])
    if not isinstance(mods, list):
        errors.append(f"command[{index}] mods must be a list")
    else:
        allowed = {"slow", "fast", "careful", "avoid", "repeat", "invert"}
        unknown = [m for m in mods if m not in allowed]
        if unknown:
            errors.append(f"command[{index}] unknown mods {unknown}")

    rules = SKILLS[skill]
    for field, rule in rules.items():
        if rule == "required":
            if not command.get(field):
                errors.append(f"command[{index}] {skill} requires {field!r}")
            continue
        if isinstance(rule, tuple) and field in (
            "distance_m", "angle_deg", "standoff_m", "turns"
        ):
            value = command.get(field)
            if value is None:
                continue
            if not _is_number(value):
                errors.append(f"command[{index}] {field} must be numeric")
            elif not (rule[0] <= float(value) <= rule[1]):
                errors.append(
                    f"command[{index}] {field}={value} outside [{rule[0]}, {rule[1]}]"
                )
        elif isinstance(rule, tuple) and field in ("direction", "target", "heading"):
            value = command.get(field)
            if value is not None and value not in rule:
                errors.append(f"command[{index}] {field}={value!r} not in {rule}")

    if skill == "TURN_UNTIL":
        target = command.get("target")
        if target == "place" and not command.get("place"):
            errors.append(f"command[{index}] TURN_UNTIL target=place requires place")
        if target == "heading" and not command.get("heading"):
            errors.append(f"command[{index}] TURN_UNTIL target=heading requires heading")
    if skill == "MOVE_UNTIL" and command.get("target") == "place" and not command.get("place"):
        errors.append(f"command[{index}] MOVE_UNTIL target=place requires place")
    if skill == "PATROL":
        places = command.get("places")
        if not isinstance(places, list) or not places:
            errors.append(f"command[{index}] PATROL requires a non-empty places list")
        repetitions = command.get("repetitions")
        if repetitions is not None and not (
            _is_number(repetitions) and 1 <= int(repetitions) <= 5
        ):
            errors.append(f"command[{index}] PATROL repetitions outside [1, 5]")

    return errors


def is_executable(doc: Any) -> bool:
    """True when the contract asks ARV to act (accepted or review with commands)."""
    if not isinstance(doc, dict):
        return False
    return doc.get("status") in ("accepted", "review") and bool(doc.get("commands"))
