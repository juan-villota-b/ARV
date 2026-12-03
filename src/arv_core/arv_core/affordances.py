"""Affordance filter: what the robot is allowed to do right now.

PLAN.md section 6.2. A skill whose preconditions or parameter ranges fail is not
executed; the reason is reported. Configuration is a YAML file so the policy can
change without touching code.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

DEFAULT_AFFORDANCES: dict[str, dict[str, Any]] = {
    "MOVE_DISTANCE": {
        "distance_m": {"min": 0.05, "max": 5.0},
        "preconditions": ["odometry"],
        "guards": {"clearance_m": 0.25, "backward_clearance_m": 0.20},
    },
    "ROTATE": {"angle_deg": {"min": -180.0, "max": 180.0}, "preconditions": ["odometry"]},
    "RETREAT": {
        "distance_m": {"min": 0.05, "max": 1.0},
        "preconditions": ["odometry"],
        "guards": {"backward_clearance_m": 0.20},
    },
    "MOVE_UNTIL": {"preconditions": ["lidar"]},
    "TURN_UNTIL": {"preconditions": ["odometry"]},
    "GOTO": {"preconditions": ["map_loaded", "localized"]},
    "APPROACH": {
        "standoff_m": {"min": 0.2, "max": 2.0},
        "preconditions": ["map_loaded", "localized"],
    },
    "RETURN_HOME": {"preconditions": ["map_loaded", "localized"]},
    "SPIN": {"turns": {"min": 0.5, "max": 20.0}, "preconditions": ["odometry"]},
    "PATROL": {"preconditions": ["map_loaded", "localized"]},
    "PAUSE": {},
    "RESUME": {},
    "STOP": {},
    "STATUS": {},
}

TURN_UNTIL_PLACE_NEEDS_MAP = {"map_loaded", "localized"}
MOVE_UNTIL_PLACE_NEEDS_MAP = {"map_loaded", "localized"}


class AffordanceError(ValueError):
    pass


class Affordances:
    def __init__(self, rules: dict[str, dict[str, Any]]):
        self.rules = rules

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Affordances":
        rules = {k: dict(v) for k, v in DEFAULT_AFFORDANCES.items()}
        if path is not None:
            path = Path(path)
            if path.exists():
                with path.open("r", encoding="utf-8") as handle:
                    data = yaml.safe_load(handle) or {}
                skills = data.get("skills", data)
                if not isinstance(skills, dict):
                    raise AffordanceError(f"{path} must contain a 'skills' mapping")
                for name, override in skills.items():
                    if not isinstance(override, dict):
                        raise AffordanceError(f"affordance for {name!r} must be a mapping")
                    rules.setdefault(name, {}).update(override)
        return cls(rules)

    def check(self, skill: str, params: dict[str, Any], context: dict[str, Any]) -> list[str]:
        """Return a list of failed precondition/range reasons."""
        rule = self.rules.get(skill)
        if rule is None:
            return [f"skill {skill} has no affordance rule"]

        reasons: list[str] = []
        preconditions = set(rule.get("preconditions", []))
        if skill == "TURN_UNTIL" and params.get("mode") == "place":
            preconditions |= TURN_UNTIL_PLACE_NEEDS_MAP
        if skill == "MOVE_UNTIL" and params.get("mode") == "place":
            preconditions |= MOVE_UNTIL_PLACE_NEEDS_MAP
        for precondition in sorted(preconditions):
            if not context.get(precondition, False):
                reasons.append(f"precondition not met: {precondition}")

        for key, limits in rule.items():
            if not isinstance(limits, dict) or "min" not in limits:
                continue
            value = params.get(key)
            if value is None:
                continue
            if float(value) < float(limits["min"]) or float(value) > float(limits["max"]):
                reasons.append(
                    f"{key}={value} outside [{limits['min']}, {limits['max']}]"
                )

        guards = rule.get("guards") or {}
        clearance = context.get("clearance_m")
        if skill in ("MOVE_DISTANCE", "MOVE_UNTIL") and clearance is not None:
            required = guards.get("clearance_m")
            if required is not None and float(clearance) < float(required):
                direction = "behind" if params.get("direction") == "backward" else "ahead"
                reasons.append(
                    f"obstacle {direction}: clearance {float(clearance):.2f} m < {required} m"
                )
        if skill == "RETREAT":
            rear = context.get("rear_clearance_m")
            required = guards.get("backward_clearance_m")
            if rear is not None and required is not None and float(rear) < float(required):
                reasons.append(
                    f"obstacle behind: clearance {float(rear):.2f} m < {required} m"
                )
        return reasons
