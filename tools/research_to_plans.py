#!/usr/bin/env python3
"""Convert the researched real-house JSON into plan files for plan2world."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "research" / "floorplans.json"
OUT = ROOT / "maps" / "plans"


def slugify(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", stripped.casefold())).strip("_")


def extra_aliases(name: str) -> list[str]:
    aliases = [name, name.replace("_", " "), name.replace("_", "-")]
    if name.startswith("bano"):
        aliases += ["baño", "bano", "aseo", "bathroom", "wc", "servicio"]
    if name.startswith("sala"):
        aliases += ["sala", "sala de estar", "living", "comedor", "sala comedor"]
    if name.startswith("dormitorio"):
        aliases += ["dormitorio", "habitación", "habitacion", "cuarto", "bedroom"]
        suffix = name.split("_")[-1]
        if suffix.isdigit():
            aliases += [f"habitación {suffix}", f"habitacion {suffix}", f"cuarto {suffix}"]
    if name.startswith("pasillo"):
        aliases += ["pasillo", "corredor", "hall", "corridor"]
    if name == "cocina":
        aliases += ["cocina", "kitchen"]
    if name == "comedor":
        aliases += ["comedor", "dining room"]
    return aliases


def convert(house: dict) -> dict:
    rooms = []
    for room in house["rooms"]:
        name = slugify(room["name"])
        aliases = []
        for alias in [*extra_aliases(name), *room.get("aliases", [])]:
            if alias and alias not in aliases:
                aliases.append(alias)
        rooms.append(
            {
                "name": name,
                "display_name": room["name"],
                "aliases": aliases,
                "center": room["center"],
                "size": room["size"],
                "pose": room.get("pose", [room["center"][0], room["center"][1], 0.0]),
                "tolerance_xy": 0.30,
            }
        )
    return {
        "slug": house["slug"],
        "title": house["title"],
        "source_url": house.get("source_url", ""),
        "license": house.get("license", ""),
        "estimated": house.get("estimated", False),
        "footprint": house.get("footprint", {}),
        "wall_height_m": house.get("wall_height_m", 2.5),
        "wall_thickness_m": house.get("wall_thickness_m", 0.12),
        "start": house["start"],
        "seal_exterior": True,
        "walls": house["walls"],
        "doors": house.get("doors", []),
        "rooms": rooms,
    }


def main() -> None:
    data = json.loads(RESEARCH.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    for house in data["houses"]:
        plan = convert(house)
        path = OUT / f"{plan['slug']}.json"
        path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{path}: {len(plan['rooms'])} rooms, {len(plan['walls'])} walls (sealed)")


if __name__ == "__main__":
    main()
