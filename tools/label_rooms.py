#!/usr/bin/env python3
"""Name the rooms of an explored house and export ARV + CORTEX configuration.

Usage:
  tools/label_rooms.py --map maps/msd-040a1411-piso-compacto_explored.yaml
  tools/label_rooms.py --map ... --labels-in labels.json --headless

The GUI opens with the map; click a room, type its name and save. The tool
writes ``sites/site_<house>.yaml`` and ``cortex/configs/site_<house>.json``
with the same IDs and aliases. ``--headless`` is for tests and CI.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "arv_core"))
sys.path.insert(0, str(ROOT / "src" / "arv_explore"))

from arv_explore.labeler import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main([*sys.argv[1:], "--repo-root", str(ROOT)]))
