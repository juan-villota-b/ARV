"""Site model: named places resolved to poses.

A site is a YAML file that binds names (and aliases) to poses in the map frame.
The robot never receives the word "kitchen"; it receives a pose. This is the
core design decision documented in PLAN.md section 5.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def normalize_name(text: str) -> str:
    """Case-, accent- and punctuation-insensitive key used for lookup."""
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in stripped)
    return " ".join(cleaned.casefold().split())


@dataclass(frozen=True)
class Waypoint:
    name: str
    x: float
    y: float
    yaw: float = 0.0
    tolerance_xy: float = 0.20
    tolerance_yaw: float = 0.30
    aliases: tuple[str, ...] = field(default_factory=tuple)

    @property
    def pose(self) -> tuple[float, float, float]:
        return (self.x, self.y, self.yaw)

    def distance_to(self, x: float, y: float) -> float:
        return math.hypot(self.x - x, self.y - y)


class SiteError(ValueError):
    """Raised when a site file is inconsistent."""


class Site:
    """Parsed site: waypoints plus metadata."""

    def __init__(self, name: str, waypoints: dict[str, Waypoint], data: dict[str, Any], path: Path | None = None):
        self.name = name
        self.waypoints = waypoints
        self.data = data
        self.path = path
        self._index: dict[str, str] = {}
        for waypoint in waypoints.values():
            for key in (waypoint.name, *waypoint.aliases):
                normalized = normalize_name(key)
                if not normalized:
                    continue
                existing = self._index.get(normalized)
                if existing is not None and existing != waypoint.name:
                    raise SiteError(
                        f"alias {key!r} maps to both {existing!r} and {waypoint.name!r}"
                    )
                self._index[normalized] = waypoint.name

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls, path: str | Path) -> "Site":
        path = Path(path)
        if not path.exists():
            raise SiteError(f"site file not found: {path}")
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        if not isinstance(data, dict):
            raise SiteError(f"site {path} is not a mapping")

        raw_waypoints = data.get("waypoints") or {}
        if not isinstance(raw_waypoints, dict) or not raw_waypoints:
            raise SiteError(f"site {path} has no waypoints")

        waypoints: dict[str, Waypoint] = {}
        for name, entry in raw_waypoints.items():
            if not isinstance(entry, dict) or "pose" not in entry:
                raise SiteError(f"waypoint {name!r} has no pose")
            pose = entry["pose"]
            if not isinstance(pose, (list, tuple)) or len(pose) not in (2, 3):
                raise SiteError(f"waypoint {name!r} pose must be [x, y] or [x, y, yaw]")
            tolerance = entry.get("tolerance") or {}
            waypoints[str(name)] = Waypoint(
                name=str(name),
                x=float(pose[0]),
                y=float(pose[1]),
                yaw=float(pose[2]) if len(pose) == 3 else 0.0,
                tolerance_xy=float(tolerance.get("xy", 0.20)),
                tolerance_yaw=float(tolerance.get("yaw", 0.30)),
                aliases=tuple(str(a) for a in (entry.get("aliases") or [])),
            )

        return cls(
            name=str(data.get("name", path.stem)),
            waypoints=waypoints,
            data=data,
            path=path,
        )

    # --------------------------------------------------------------- queries
    def resolve(self, query: str | None) -> Waypoint | None:
        if not query:
            return None
        key = normalize_name(query)
        name = self._index.get(key)
        if name is None:
            # Spanish articles and motion prepositions are not part of a place
            # name: "la sala", "ve a la cocina", "del baño" all resolve.
            for prefix in (
                "ve a la ", "ve al ", "ve a ", "ir a la ", "ir al ", "ir a ",
                "a la ", "al ", "de la ", "del ", "en la ", "en el ",
                "la ", "el ", "los ", "las ",
            ):
                if key.startswith(prefix):
                    name = self._index.get(key[len(prefix):])
                    if name is not None:
                        break
        if name is None:
            return None
        return self.waypoints[name]

    def known_places(self) -> list[str]:
        return sorted(self.waypoints)

    def home(self) -> Waypoint | None:
        for candidate in ("home", "inicio", "base", "origen"):
            waypoint = self.waypoints.get(candidate)
            if waypoint is not None:
                return waypoint
        return None

    def nearest(self, x: float, y: float) -> Waypoint | None:
        if not self.waypoints:
            return None
        return min(self.waypoints.values(), key=lambda wp: wp.distance_to(x, y))

    def bounds(self) -> tuple[float, float, float, float] | None:
        if not self.waypoints:
            return None
        xs = [wp.x for wp in self.waypoints.values()]
        ys = [wp.y for wp in self.waypoints.values()]
        return (min(xs), min(ys), max(xs), max(ys))

    def map_path(self) -> Path | None:
        raw = self.data.get("map")
        if not raw:
            return None
        candidate = Path(raw)
        if not candidate.is_absolute() and self.path is not None:
            candidate = self.path.parent / candidate
        return candidate

    def to_dict(self) -> dict[str, Any]:
        return self.data
