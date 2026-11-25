"""Sitio del robot: alias de lugares y resolución por superficie.

`configs/site.json` declara los lugares reales del sitio con sus alias. El
modelo sigue teniendo su cabeza cerrada de lugares conocidos, pero el matcher
resuelve cualquier nombre declarado sin reentrenar: «habitación 2», «baño de
visitias», etc. Si el nombre no está declarado, el decode no lo inventa.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "configs" / "site.json"


def normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    stripped = "".join(
        char for char in decomposed if unicodedata.category(char) != "Mn"
    )
    return " ".join(stripped.replace(",", " ").replace(".", " ").split())


@dataclass(frozen=True)
class Match:
    place_id: str
    start: int
    end: int


class Site:
    def __init__(self, places: list[dict]) -> None:
        self.ids = tuple(str(place["id"]) for place in places)
        aliases: list[tuple[str, str]] = []
        for place in places:
            for alias in place.get("aliases", ()):
                normalized = normalize(str(alias))
                if normalized:
                    aliases.append((normalized, str(place["id"])))
        aliases.sort(key=lambda item: -len(item[0]))
        self._aliases = tuple(aliases)

    def find(self, text: str) -> list[Match]:
        normalized = normalize(text)
        covered: list[tuple[int, int]] = []
        found: list[Match] = []
        for alias, place_id in self._aliases:
            start = 0
            while True:
                index = normalized.find(alias, start)
                if index == -1:
                    break
                end = index + len(alias)
                left_ok = index == 0 or not normalized[index - 1].isalnum()
                right_ok = end == len(normalized) or not normalized[end].isalnum()
                inside = any(begin <= index and end <= finish for begin, finish in covered)
                # «la habitación» no puede resolver «la habitación 5»: si el
                # alias no incluye el número que sigue, el nombre está calificado
                # y no es el alias declarado.
                follows_number = (
                    end < len(normalized)
                    and normalized[end:].lstrip()[:1].isdigit()
                    and not alias.rstrip()[-1:].isdigit()
                )
                if left_ok and right_ok and not inside and not follows_number:
                    covered.append((index, end))
                    found.append(Match(place_id, index, end))
                start = index + 1
        found.sort(key=lambda match: match.start)
        return found

    def match(self, text: str) -> str | None:
        ids = {match.place_id for match in self.find(text)}
        return next(iter(ids)) if len(ids) == 1 else None

    def match_all(self, text: str) -> list[str]:
        places: list[str] = []
        for match in self.find(text):
            if not places or places[-1] != match.place_id:
                places.append(match.place_id)
        return places


@lru_cache(maxsize=1)
def load_default() -> Site:
    if DEFAULT_PATH.exists():
        data = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
        return Site(data.get("places", []))
    return Site([])


def configure(path: str | Path | None = None) -> Path:
    """Cambia el sitio por defecto sin tocar el código ni reentrenar.

    `path=None` vuelve al `configs/site.json` del repositorio. El resultado es
    el archivo efectivo, útil para reportarlo junto con cada inferencia.
    """
    global DEFAULT_PATH
    DEFAULT_PATH = Path(path) if path is not None else ROOT / "configs" / "site.json"
    load_default.cache_clear()
    return DEFAULT_PATH
