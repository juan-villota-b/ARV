"""Contract -> deterministic plan.

This is the translation layer the project brief asks for: CORTEX emits a
contract, this module turns each command into a resolved, range-checked,
deterministic step that the executor can run without any language model in the
loop. Pure Python, fully unit-tested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from . import contract as contract_module
from . import motion
from .affordances import Affordances
from .site import Site, SiteError, Waypoint


@dataclass
class Step:
    skill: str
    params: dict[str, Any] = field(default_factory=dict)
    mods: list[str] = field(default_factory=list)
    source_index: int = 0
    command: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill": self.skill,
            "params": self.params,
            "mods": self.mods,
            "source_index": self.source_index,
        }


@dataclass
class Plan:
    accepted: bool
    steps: list[Step] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "status": self.status,
            "steps": [step.to_dict() for step in self.steps],
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _pose_of(waypoint: Waypoint) -> dict[str, Any]:
    return {
        "name": waypoint.name,
        "x": waypoint.x,
        "y": waypoint.y,
        "yaw": waypoint.yaw,
        "tolerance_xy": waypoint.tolerance_xy,
        "tolerance_yaw": waypoint.tolerance_yaw,
    }


def _distance_from(command: dict[str, Any], default: float = 1.0) -> float:
    value = command.get("distance_m")
    if value is not None:
        return float(value)
    magnitude = command.get("magnitude")
    return default * motion.MAGNITUDE_FACTOR.get(str(magnitude), 1.0)


def _angle_from(command: dict[str, Any], default_deg: float = 90.0) -> float:
    value = command.get("angle_deg")
    if value is not None:
        return float(value)
    magnitude = command.get("magnitude")
    return default_deg * motion.MAGNITUDE_FACTOR.get(str(magnitude), 1.0)


def _resolve_place(site: Site, place: str | None, errors: list[str], index: int) -> Waypoint | None:
    waypoint = site.resolve(place)
    if waypoint is None:
        known = ", ".join(site.known_places())
        errors.append(
            f"command[{index}] unknown place {place!r}; known places: {known}"
        )
    return waypoint


def plan(
    doc: dict[str, Any],
    site: Site,
    affordances: Affordances | None = None,
    context: dict[str, Any] | None = None,
) -> Plan:
    """Validate a contract and produce executable steps."""
    affordances = affordances or Affordances.load()
    context = context or {"odometry": True, "lidar": True, "map_loaded": False, "localized": False}
    errors = contract_module.validate(doc)
    status = doc.get("status") if isinstance(doc, dict) else None
    if errors:
        return Plan(accepted=False, errors=errors, status=status)
    if not contract_module.is_executable(doc):
        return Plan(
            accepted=False,
            errors=[f"contract status {status!r} is not executable"],
            status=status,
        )

    commands = doc.get("commands", [])
    relation = doc.get("relation") or "sequence"
    steps: list[Step] = []
    resolved_errors: list[str] = []
    warnings: list[str] = []

    if relation == "alternative":
        # First command that resolves and passes affordances wins.
        for index, command in enumerate(commands):
            candidate, candidate_errors = _plan_command(index, command, site, affordances, context)
            if candidate is not None and not candidate_errors:
                steps = [candidate]
                resolved_errors = []
                break
            resolved_errors.extend(candidate_errors)
        else:
            return Plan(accepted=False, errors=resolved_errors, status=status)
    else:
        for index, command in enumerate(commands):
            step, step_errors = _plan_command(index, command, site, affordances, context)
            if step_errors:
                resolved_errors.extend(step_errors)
            if step is not None:
                steps.append(step)

    if resolved_errors:
        return Plan(accepted=False, errors=resolved_errors, status=status)
    if not steps:
        return Plan(accepted=False, errors=["no executable commands"], status=status)

    return Plan(accepted=True, steps=steps, errors=[], warnings=warnings, status=status)


def _plan_command(
    index: int,
    command: dict[str, Any],
    site: Site,
    affordances: Affordances,
    context: dict[str, Any],
) -> tuple[Step | None, list[str]]:
    skill = command.get("skill")
    mods = list(command.get("mods") or [])
    params: dict[str, Any] = {}

    if skill == "MOVE_DISTANCE":
        distance = _distance_from(command)
        direction = command.get("direction") or "forward"
        if "invert" in mods:
            direction = "backward" if direction == "forward" else "forward"
        params = {"distance_m": distance, "direction": direction}

    elif skill == "RETREAT":
        params = {"distance_m": _distance_from(command, default=0.5)}

    elif skill == "ROTATE":
        angle = _angle_from(command)
        if "invert" in mods:
            angle = -angle
        params = {"angle_deg": angle}

    elif skill == "GOTO":
        waypoint = _resolve_place(site, command.get("place"), [], index)
        if waypoint is None:
            return None, [
                f"command[{index}] unknown place {command.get('place')!r}; "
                f"known places: {', '.join(site.known_places())}"
            ]
        params = {"target": _pose_of(waypoint)}

    elif skill == "APPROACH":
        waypoint = _resolve_place(site, command.get("place"), [], index)
        if waypoint is None:
            return None, [
                f"command[{index}] unknown place {command.get('place')!r}; "
                f"known places: {', '.join(site.known_places())}"
            ]
        standoff = float(command.get("standoff_m") or 0.6)
        x, y, yaw = motion.approach_goal(waypoint.x, waypoint.y, waypoint.yaw, standoff)
        target = dict(_pose_of(waypoint))
        target.update({"x": x, "y": y, "yaw": yaw, "parent": waypoint.name})
        params = {"target": target, "standoff_m": standoff}

    elif skill == "RETURN_HOME":
        home = site.home()
        if home is None:
            return None, [f"command[{index}] site has no home waypoint"]
        params = {"target": _pose_of(home)}

    elif skill == "PATROL":
        places = command.get("places") or []
        targets = []
        for place in places:
            waypoint = site.resolve(place)
            if waypoint is None:
                return None, [
                    f"command[{index}] unknown place {place!r}; "
                    f"known places: {', '.join(site.known_places())}"
                ]
            targets.append(_pose_of(waypoint))
        repetitions = int(command.get("repetitions") or 1)
        params = {"targets": targets, "repetitions": repetitions}

    elif skill == "MOVE_UNTIL":
        target = command.get("target") or "obstacle"
        params = {"mode": target}
        if target == "place":
            waypoint = _resolve_place(site, command.get("place"), [], index)
            if waypoint is None:
                return None, [
                    f"command[{index}] unknown place {command.get('place')!r}; "
                    f"known places: {', '.join(site.known_places())}"
                ]
            params["target_pose"] = _pose_of(waypoint)
        params["max_distance_m"] = 5.0

    elif skill == "TURN_UNTIL":
        target = command.get("target") or "heading"
        params = {"mode": target}
        if target == "place":
            waypoint = _resolve_place(site, command.get("place"), [], index)
            if waypoint is None:
                return None, [
                    f"command[{index}] unknown place {command.get('place')!r}; "
                    f"known places: {', '.join(site.known_places())}"
                ]
            params["target_pose"] = _pose_of(waypoint)
        else:
            heading = str(command.get("heading") or "north").lower()
            if heading not in motion.HEADING_RAD:
                return None, [f"command[{index}] unknown heading {heading!r}"]
            params["heading_rad"] = motion.HEADING_RAD[heading]

    elif skill == "SPIN":
        turns = float(command.get("turns") or 1.0)
        if "invert" in mods:
            turns = -turns
        params = {"turns": turns}

    elif skill in ("PAUSE", "RESUME", "STOP", "STATUS"):
        params = {}

    else:
        return None, [f"command[{index}] skill {skill!r} has no executor"]

    context_with_clearance = dict(context)
    if skill == "MOVE_DISTANCE" and params.get("direction") == "backward":
        context_with_clearance["clearance_m"] = context_with_clearance.get("rear_clearance_m")
    reasons = affordances.check(skill, params, context_with_clearance)
    if reasons:
        return None, [f"command[{index}] {skill}: {reason}" for reason in reasons]

    return Step(skill=skill, params=params, mods=mods, source_index=index, command=dict(command)), []
