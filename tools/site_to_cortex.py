#!/usr/bin/env python3
"""Export an ARV site to the CORTEX place vocabulary (JSON).

CORTEX resolves place names against its own ``configs/site*.json``. If that
file advertises rooms the ARV site does not have ("oficina"), CORTEX accepts the
order and ARV rejects it later. Exporting the actual site keeps both halves on
the same vocabulary without retraining the model.

Usage:
  tools/site_to_cortex.py                     # every site_msd-*.yaml
  tools/site_to_cortex.py sites/site_x.yaml   # one site
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def export(site_path: Path) -> Path:
    data = yaml.safe_load(site_path.read_text(encoding="utf-8")) or {}
    waypoints = data.get("waypoints") or {}
    places = []
    for name, entry in waypoints.items():
        aliases = [str(name), str(name).replace("_", " ")]
        aliases.extend(str(alias) for alias in entry.get("aliases", []))
        # Keep the order stable and drop duplicates.
        seen: set[str] = set()
        unique = []
        for alias in aliases:
            key = " ".join(alias.casefold().split())
            if key and key not in seen:
                seen.add(key)
                unique.append(alias)
        places.append({"id": str(name), "aliases": unique})
    slug = site_path.stem.removeprefix("site_")
    output = ROOT / "cortex" / "configs" / f"site_{slug}.json"
    output.write_text(
        json.dumps(
            {
                "description": f"Generado por tools/site_to_cortex.py desde {site_path.relative_to(ROOT)}",
                "places": places,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sites", nargs="*", help="site YAML files (default: all site_msd-*.yaml)")
    args = parser.parse_args()
    paths = [Path(item) for item in args.sites] or sorted(
        (ROOT / "sites").glob("site_msd-*.yaml")
    )
    for path in paths:
        print(f"{export(path)}")


if __name__ == "__main__":
    main()
