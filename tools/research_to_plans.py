#!/usr/bin/env python3
"""Convert the researched real-house JSON into plan files for plan2world."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from plan2world import assign_waypoint_poses

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "research" / "floorplans.json"
OUT = ROOT / "maps" / "plans"


def slugify(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", stripped.casefold())).strip("_")


NUMBER_WORDS = {
    "1": "uno",
    "2": "dos",
    "3": "tres",
    "4": "cuatro",
    "5": "cinco",
    "6": "seis",
    "7": "siete",
    "8": "ocho",
    "9": "nueve",
    "10": "diez",
}


def extra_aliases(name: str) -> list[str]:
    aliases = [name, name.replace("_", " "), name.replace("_", "-")]
    suffix = name.split("_")[-1]
    word = NUMBER_WORDS.get(suffix) if suffix.isdigit() else None
    if name.startswith("bano"):
        aliases += ["baño", "bano", "aseo", "bathroom", "wc", "servicio"]
        if word:
            aliases += [f"baño {suffix}", f"bano {suffix}", f"aseo {suffix}",
                        f"baño {word}", f"bano {word}", f"aseo {word}"]
    if name.startswith("sala"):
        aliases += ["sala", "sala de estar", "living", "comedor", "sala comedor"]
    if name.startswith("dormitorio"):
        aliases += ["dormitorio", "habitación", "habitacion", "cuarto", "bedroom"]
        if suffix.isdigit():
            aliases += [f"habitación {suffix}", f"habitacion {suffix}", f"cuarto {suffix}",
                        f"dormitorio {suffix}"]
            if word:
                aliases += [f"habitación {word}", f"habitacion {word}",
                            f"cuarto {word}", f"dormitorio {word}"]
    if name.startswith("pasillo"):
        aliases += ["pasillo", "corredor", "hall", "corridor"]
        if word:
            aliases += [f"pasillo {suffix}", f"corredor {suffix}",
                        f"pasillo {word}", f"corredor {word}"]
    if name == "cocina":
        aliases += ["cocina", "kitchen"]
    if name == "comedor":
        aliases += ["comedor", "dining room"]
    return aliases


def display_name(name: str, bathroom_total: int) -> str:
    """Human label for the map: habitación N, baño, sala, corredor, cocina."""
    if name.startswith("dormitorio"):
        suffix = name.split("_")[-1]
        return f"habitación {suffix}" if suffix.isdigit() else "habitación"
    if name.startswith("bano"):
        suffix = name.split("_")[-1]
        return f"baño {suffix}" if bathroom_total > 1 and suffix.isdigit() else "baño"
    if name.startswith("sala"):
        return "sala"
    if name.startswith("pasillo"):
        return "corredor"
    return str(name).replace("_", " ")


def convert(house: dict) -> dict:
    rooms = []
    bathroom_total = sum(1 for room in house["rooms"] if slugify(room["name"]).startswith("bano"))
    for room in house["rooms"]:
        name = slugify(room["name"])
        aliases = []
        for alias in [*extra_aliases(name), *room.get("aliases", [])]:
            if alias and alias not in aliases:
                aliases.append(alias)
        rooms.append(
            {
                "name": name,
                "display_name": display_name(name, bathroom_total),
                "aliases": aliases,
                "center": room["center"],
                "size": room["size"],
                "pose": room.get("pose", [room["center"][0], room["center"][1], 0.0]),
                "tolerance_xy": 0.30,
            }
        )
    plan = {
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
    assign_waypoint_poses(plan)
    return plan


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
